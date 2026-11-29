#include <Arduino.h>
#include <stdio.h>
#include "config.h"
#include "latency.h"

namespace {
bool enabled = false, context = false;
uint16_t sequence;
uint32_t received_at;
uint8_t outcome;
struct Event { char kind; uint16_t seq; uint8_t axis; uint32_t a, b; int16_t status; };
const uint8_t CAPACITY = 12;
Event events[CAPACITY];
uint8_t head = 0, count = 0;
uint32_t dropped = 0;
struct Axis {
    int target, actual;
    uint16_t seq;
    uint32_t feedback_at, ended, query_at;
    bool baseline, pending, query_valid, unsafe;
};
Axis axes[2] = {};
int index_of(uint16_t id) { return id == MOTOR1_CAN_ID ? 0 : id == MOTOR2_CAN_ID ? 1 : -1; }
void push(char kind, uint16_t seq, uint8_t axis, uint32_t a, uint32_t b, int16_t status) {
    if (count == CAPACITY) { ++dropped; return; }
    events[(head + count) % CAPACITY] = {kind, seq, axis, a, b, status};
    ++count;
}
void cancel(Axis& a, uint8_t axis, uint8_t reason) {
    if (a.pending) push('R', a.seq, axis, 0, 0, reason);
    a.pending = false;
}
}
bool latency_enabled() { return enabled; }
void latency_enable(bool value) {
    enabled = value; context = false; count = head = 0; dropped = 0;
    for (auto& a : axes) a = {};
    if (value) push('H', 0, 0, 1, 0, 0); // protocol version
}
void latency_begin(uint16_t seq, uint32_t received) {
    context = enabled; sequence = seq; received_at = received; outcome = 0;
}
void latency_status(uint8_t status) { if (context) outcome = status; }
void latency_end() {
    if (context) push('C', sequence, 0, micros() - received_at, 0, outcome);
    context = false;
}
void latency_can(uint16_t id, int rpm, uint32_t begin, uint32_t end, bool ok) {
    if (!enabled) return;
    int i = index_of(id); if (i < 0) return;
    Axis& a = axes[i];
    if (context) {
        push('B', sequence, id, begin - received_at, 0, 0);
        push('E', sequence, id, end - begin, 0, ok ? 0 : 1);
        push('T', sequence, id, end, a.feedback_at, rpm);
    }
    if (!ok) { cancel(a, id, 3); a.baseline = false; return; }
    if (rpm == a.target) return; // identical heartbeats must not restart the timer
    cancel(a, id, 2); // superseded
    const bool eligible = context && !a.unsafe && a.target == 0 && rpm != 0 && a.baseline &&
        abs(a.actual) <= 1 && (uint32_t)(begin - a.feedback_at) <= 200000UL;
    a.target = rpm;
    if (eligible) {
        a.seq = sequence; a.ended = end; a.pending = true;
        push('A', sequence, id, end, begin - a.feedback_at, 0);
    } else if (context && rpm != 0) push('R', sequence, id, 0, 0, 5);
    a.baseline = false;
}
void latency_query(uint16_t id, uint32_t begin) {
    int i = index_of(id); if (!enabled || i < 0) return;
    axes[i].query_at = begin; axes[i].query_valid = true;
}
void latency_query_timeout(uint16_t id) {
    int i = index_of(id); if (!enabled || i < 0) return;
    axes[i].unsafe = true; axes[i].baseline = false; axes[i].query_valid = false;
    cancel(axes[i], id, 6); // replies have no transaction IDs: censor this axis for the session
    push('Q', 0, id, 0, 0, 6);
}
void latency_feedback(uint16_t id, int rpm, uint32_t received) {
    int i = index_of(id); if (!enabled || i < 0) return;
    Axis& a = axes[i];
    push('F', a.pending ? a.seq : 0, id, received,
         a.query_valid ? received - a.query_at : 0, rpm);
    a.actual = rpm; a.feedback_at = received; a.baseline = true;
    if (a.pending && (uint32_t)(received - a.ended) > 1000000UL)
        cancel(a, id, 4);
    if (a.pending && a.query_valid &&
        (uint32_t)(a.query_at - a.ended) < 1000000UL &&
        abs(rpm) >= 2) {
        push('R', a.seq, id, received - a.ended, received - a.query_at, 0);
        a.pending = false;
    }
    a.query_valid = false;
}
void latency_service() {
    if (!enabled) return;
    for (uint8_t i = 0; i < 2; ++i)
        if (axes[i].pending && (uint32_t)(micros() - axes[i].ended) > 1000000UL)
            cancel(axes[i], i == 0 ? MOTOR1_CAN_ID : MOTOR2_CAN_ID, 4);
    char line[63];
    if (count) {
        const Event& e = events[head];
        int n = snprintf(line, sizeof(line), "LAT,%c,%u,%u,%lu,%lu,%d\n", e.kind,
            e.seq, e.axis, (unsigned long)e.a, (unsigned long)e.b, e.status);
        if (n > 0 && n < (int)sizeof(line) && Serial.availableForWrite() >= n) {
            Serial.write((uint8_t*)line, n); head = (head + 1) % CAPACITY; --count;
        }
    } else if (dropped) {
        int n = snprintf(line, sizeof(line), "LAT,D,0,0,%lu,0,0\n", (unsigned long)dropped);
        if (Serial.availableForWrite() >= n) { Serial.write((uint8_t*)line, n); dropped = 0; }
    }
}
