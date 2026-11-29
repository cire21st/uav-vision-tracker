#pragma once
#include <stdint.h>

// T,1 starts a new relative-angle session; T,0 disables polling.
void telemetry_enable(bool enabled);
void telemetry_update();
// Call only after a successful 0xF6 transmission, with the clamped RPM.
void telemetry_target(uint16_t id, int rpm);
