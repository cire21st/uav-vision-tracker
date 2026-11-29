#include <Arduino.h>
#include <mcp_can.h>
#include "config.h"
#include "can_comm.h"
#include "motor_telemetry.h"
#include "latency.h"

// Shared controller owned by can_comm.cpp; never initialize a second MCP2515.
extern MCP_CAN CAN;
namespace {
struct Axis {
    int rpm;
    float angle;
    uint32_t integrated_at;
    int64_t origin;
    bool has_origin;
};
Axis axes[2] = {};
const uint16_t ids[2] = {MOTOR1_CAN_ID, MOTOR2_CAN_ID};
bool active = false;
uint32_t started, last_poll;
uint8_t slot = 0;
bool waiting[2][2] = {};
uint32_t requested_at[2][2] = {};
struct Stats {
    uint16_t queries, tx_fail, rx, speed, angle, bad_crc, bad_length, late;
};
Stats stats[2] = {};
uint32_t last_stats = 0, last_unknown = 0;

void integrate(Axis& a, uint32_t now) {
    if (a.has_origin) a.angle += a.rpm * 0.000006f * (uint32_t)(now - a.integrated_at);
    a.integrated_at = now;
}
}

void telemetry_target(uint16_t id, int rpm) {
    for (uint8_t i = 0; i < 2; ++i) {
        if (ids[i] != id) continue;
        integrate(axes[i], micros());
        axes[i].rpm = rpm;
    }
}

void telemetry_enable(bool enabled) {
    active = enabled;
    for (uint8_t i = 0; i < 2; ++i)
        for (uint8_t j = 0; j < 2; ++j) waiting[i][j] = false;
    last_stats = millis();
    started = millis();
    last_poll = started;
    slot = 0;
    for (uint8_t i = 0; i < 2; ++i) {
        stats[i] = {};
        axes[i].angle = 0;
        axes[i].has_origin = false;
        axes[i].integrated_at = micros();
    }
    Serial.println(enabled ? "Telemetry: ON" : "Telemetry: OFF");
}

void telemetry_update() {
    // Drain acknowledgements even while telemetry is off. Bound work per loop.
    for (uint8_t n = 0; n < 8 && CAN.checkReceive() == CAN_MSGAVAIL; ++n) {
        unsigned long id;
        byte len = 0, data[8] = {};
        if (CAN.readMsgBuf(&id, &len, data) != CAN_OK) break;
        const uint32_t received_us = micros();
        if (!active) continue;
        const uint8_t axis_index = id == ids[0] ? 0 : id == ids[1] ? 1 : 2;
        if (axis_index == 2) {
            if (millis() - last_unknown >= 1000UL) {
                last_unknown = millis();
                Serial.print(F("CANRAW,unknown_id=")); Serial.print(id, HEX);
                Serial.print(F(",len=")); Serial.print(len);
                for (uint8_t j = 0; j < len; ++j) {
                    Serial.print(','); Serial.print(data[j], HEX);
                }
                Serial.println();
            }
            continue;
        }
        Stats& s = stats[axis_index];
        ++s.rx;
        if (data[0] != 0x31 && data[0] != 0x32) continue;
        const uint8_t kind = data[0] == 0x32 ? 0 : 1;
        const uint8_t cmd = data[0];
        if (len != (cmd == 0x32 ? 4 : 8)) { ++s.bad_length; continue; }
        if (!waiting[axis_index][kind] || millis() - requested_at[axis_index][kind] > 250UL) {
            ++s.late;
            if (kind == 0) latency_query_timeout(id);
            continue;
        }
        uint8_t sum = (uint8_t)id;
        for (uint8_t i = 0; i < len - 1; ++i) sum += data[i];
        if (sum != data[len - 1]) { ++s.bad_crc; continue; }
        if (cmd == 0x32) ++s.speed; else ++s.angle;
        Axis& a = axes[axis_index];
        const uint32_t now = micros();
        integrate(a, now);
        float actual, target;
        if (cmd == 0x32) {
            actual = (int16_t)(((uint16_t)data[1] << 8) | data[2]);
            target = a.rpm;
            latency_feedback(id, (int)actual, received_us);
        } else {
            int64_t counts = 0;
            for (uint8_t i = 1; i <= 6; ++i) counts = (counts << 8) | data[i];
            if (data[1] & 0x80) counts -= (1LL << 48);
            if (!a.has_origin) {
                a.origin = counts;
                a.angle = 0;
                a.has_origin = true;
            }
            actual = (float)(counts - a.origin) * (360.0f / 16384.0f);
            target = a.angle;
        }
        // TEL,elapsed_ms,motor_id,command(decimal),target,actual
        if (!latency_enabled()) {
            Serial.print("TEL,"); Serial.print((uint32_t)(millis() - started));
            Serial.print(','); Serial.print(id);
            Serial.print(','); Serial.print(cmd);
            Serial.print(','); Serial.print(target, 3);
            Serial.print(','); Serial.println(actual, 3);
        }
        waiting[axis_index][kind] = false;
    }
    if (!active) return;
    uint32_t now = millis();
    if (!latency_enabled() && now - last_stats >= 1000UL) {
        last_stats = now;
        for (uint8_t i = 0; i < 2; ++i) {
            const Stats& s = stats[i];
            Serial.print(F("CANSTAT,id=")); Serial.print(ids[i]);
            Serial.print(F(",query=")); Serial.print(s.queries);
            Serial.print(F(",tx_fail=")); Serial.print(s.tx_fail);
            Serial.print(F(",rx=")); Serial.print(s.rx);
            Serial.print(F(",speed=")); Serial.print(s.speed);
            Serial.print(F(",angle=")); Serial.print(s.angle);
            Serial.print(F(",bad_crc=")); Serial.print(s.bad_crc);
            Serial.print(F(",bad_len=")); Serial.print(s.bad_length);
            Serial.print(F(",late=")); Serial.print(s.late);
            Serial.print(F(",EFLG=")); Serial.println(CAN.getError(), HEX);
        }
    }
    if (now - last_poll < 25UL) return;
    last_poll = now;
    const uint8_t pending_axis = slot / 2;
    const uint8_t kind = slot % 2;
    const uint8_t cmd = (slot % 2 == 0) ? 0x32 : 0x31;
    slot = (slot + 1) % 4;
    // Never overwrite a pending request: replies carry no transaction ID.
    if (waiting[pending_axis][kind]) {
        if (now - requested_at[pending_axis][kind] <= 250UL) return;
        waiting[pending_axis][kind] = false;
        ++stats[pending_axis].late;
        if (kind == 0) latency_query_timeout(ids[pending_axis]);
        return; // one skipped slot before retry; delayed replies remain a protocol limitation
    }
    const uint32_t query_begin = micros();
    uint8_t request[2] = {cmd, (uint8_t)(ids[pending_axis] + cmd)};
    ++stats[pending_axis].queries;
    if (can_send(ids[pending_axis], request, 2)) {
        waiting[pending_axis][kind] = true;
        requested_at[pending_axis][kind] = millis();
        if (kind == 0) latency_query(ids[pending_axis], query_begin);
    } else {
        ++stats[pending_axis].tx_fail;
        if (kind == 0) latency_query_timeout(ids[pending_axis]);
    }
}
