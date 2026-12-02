**Status: 🚧 IN PROGRESS — Stage 2 of 5 done**

**2026-11-23** — An AXI4-Lite UART slave (8E1, TX/RX FIFOs, error flags) that the core can use to print over a serial line.

```mermaid
flowchart LR
    AXI[AXI4-Lite<br/>front end] -->|TX_DATA| TXF[TX FIFO 16x8] --> TX[transmitter] --> TXO((uart_tx_o))
    RXI((uart_rx_i)) --> SYNC[2-FF sync] --> RX[receiver] --> RXF[RX FIFO 8x8] -->|RX_DATA| AXI
    AXI <--> REG[STAT / CTRL / DIV]
```

| Stage | Goal | Status |
|---|---|---|
| A | AXI front end + register read/write | ✅ |
| B | TX FIFO (`sync_fifo`) | ✅ |
| C | Transmitter | ⏳ |
| D | Receiver + RX FIFO | ⏳ |
| E | Error flags | ⏳ |

Run: `make -C verif/cocotb/axil_uart`

## Log

### 2026-11-23 20:31 — Register interface

Added the AXI-Lite front end (3-stage FSM, read priority) and the register map. A byte write to `DIV+1` was first ignored: the master sends the raw byte address (`0x11`, `wstrb=0010`) but the decode compared all 8 address bits. Fixed by decoding on `{addr[7:2], 2'b00}` and leaving the byte select to `wstrb`.

Result: PASS=3 FAIL=0 — [full log](logs/2026-11-23_2031_register-interface.log) (failing run: log not kept; passing run re-run from the commit)
Commit: 1735f7c

### 2026-11-24 — Synchronous FIFO

Wrote `rtl/periph/sync_fifo.v`: pointers with one extra wrap bit (full = MSBs differ and indexes match), first-word fall-through read, clear has priority, illegal push/pop dropped. Write pointer, read pointer and storage live in separate blocks; the storage has no reset. Lint clean.

Result: lint only, no cocotb test yet — log not kept
Commit: 8d7c8b2

### 2026-12-01 19:32 — TX FIFO hookup and stress tests

Connected the TX FIFO (TX_DATA write pushes, CTRL bit 0 clears for one cycle, STAT[2]/[3] show empty/full). The first clear decode used the TX_DATA offset and data bit 3, so sending `'H'` (0x48) would have wiped the queue; fixed and covered by `test_tx_push_not_clear`. Added edge-case and stress tests; `test_write_starvation` fails: with AR held valid by queued reads, every read wins in `s_idle` and the write waits 82 cycles for the whole burst.

Result: PASS=10 FAIL=1 — [full log](logs/2026-12-01_1932_tx-fifo-stress.log)
Commit: uncommitted (on top of 8d7c8b2)

### 2026-12-01 20:24 — Read/write arbitration fix

Replaced fixed read priority with a one-bit turn flag: it is set when a read wins while AW and W are both waiting, cleared when a write is accepted, and only blocks AR while a write is actually waiting. The first attempts updated the flag from valid levels instead of handshakes, so it flipped during the response states; that starved writes, starved a single read behind a write burst, and deadlocked a read-only burst (`test_read_flood_alone`, `test_write_flood_one_read` added). One attempt fed `awready` back into `arready` and Verilator reported `UNOPTFLAT` (combinational loop); `arready` now depends only on input valids and registers. TX FIFO stage complete.

```mermaid
flowchart LR
    V[arvalid / awvalid / wvalid] --> AR[arready]
    T[state, wr_turn] --> AR
    AR --> AW[awready / wready]
    ARD[ar_done and write waiting] -->|set| T
    WF[wr_fire] -->|clear| T
```

Result: PASS=13 FAIL=0 — [full log](logs/2026-12-01_2024_write-starvation-fix.log) (intermediate failing attempts: log not kept)
Commit: uncommitted
