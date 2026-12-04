/* Feasibility probe: C function called from VHDL via VHPIDIRECT (GHDL, NVC). */
#include <stdint.h>
#include <stdio.h>
static int32_t calls = 0;
int32_t tbf_c_mac(int32_t a, int32_t b, int32_t acc) { calls++; return acc + a * b; }
int32_t tbf_c_calls(void) { return calls; }
