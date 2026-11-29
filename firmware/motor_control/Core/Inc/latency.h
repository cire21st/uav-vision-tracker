#pragma once
#include <stdint.h>
bool latency_enabled();
void latency_enable(bool enabled);
void latency_begin(uint16_t seq, uint32_t received);
void latency_status(uint8_t status);
void latency_end();
void latency_can(uint16_t id, int rpm, uint32_t begin, uint32_t end, bool ok);
void latency_query(uint16_t id, uint32_t begin);
void latency_query_timeout(uint16_t id);
void latency_feedback(uint16_t id, int rpm, uint32_t received);
void latency_service();
