"""
cocotb testbench for rtl/periph/axil_uart.v

Structure:

    AxiLiteMaster (Python)  <--AXI-Lite-->  axil_uart (DUT)  --uart_tx-->  Python
                                                              <--uart_rx--  Python

Run from repo root:
    make -C verif/cocotb/axil_uart
"""

import random
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge, with_timeout
from cocotb.utils import get_sim_time
from cocotbext.axi import AxiLiteBus, AxiLiteMaster

# Must match the parameters used in the build below.
# A small DIV keeps serial tests fast (8 clocks per bit instead of 217).
TX_DEPTH = 16
RX_DEPTH = 8
DEFAULT_DIV = 8

# Register offsets
RX_DATA = 0x00
TX_DATA = 0x04
STAT = 0x08
CTRL = 0x0C
DIV = 0x10

# STAT bits
STAT_RX_VALID = 1 << 0
STAT_RX_FULL = 1 << 1
STAT_TX_EMPTY = 1 << 2
STAT_TX_FULL = 1 << 3
STAT_IRQ_EN = 1 << 4
STAT_RX_OVERRUN = 1 << 5
STAT_FRAME_ERR = 1 << 6
STAT_PARITY_ERR = 1 << 7
STAT_TX_DROP = 1 << 8
STAT_BREAK = 1 << 9

# CTRL bits
CTRL_CLR_TX = 1 << 0
CTRL_CLR_RX = 1 << 1
CTRL_IRQ_EN = 1 << 4


# =============================================================================
# Testbench infrastructure (boilerplate)
# =============================================================================
class TB:
    def __init__(self, dut):
        self.dut = dut

        # 100 MHz clock
        cocotb.start_soon(Clock(dut.clk, 10, unit="ns").start())

        # Serial input idles high
        dut.uart_rx.value = 1

        # AXI-Lite master model. It drives AW/W/AR valid and R/B ready.
        # reset_active_level=False because rst_n is active-low.
        self.axil = AxiLiteMaster(
            AxiLiteBus.from_prefix(dut, "s_axil"),
            dut.clk,
            dut.rst_n,
            reset_active_level=False,
        )

    async def reset(self, cycles=5):
        """Hold rst_n low for a few cycles, then release on a clock edge."""
        self.dut.rst_n.value = 0
        for _ in range(cycles):
            await RisingEdge(self.dut.clk)
        self.dut.rst_n.value = 1
        await RisingEdge(self.dut.clk)

    def set_pause(self, channel, generator):
        """
        Make the master stall a channel according to a generator.
          "aw" / "w" / "ar" : master delays raising VALID
          "b"  / "r"        : master delays raising READY
        generator yields True (= pause this cycle) or False.
        Pass generator=None to clear.
        """
        ports = {
            "aw": self.axil.write_if.aw_channel,
            "w": self.axil.write_if.w_channel,
            "b": self.axil.write_if.b_channel,
            "ar": self.axil.read_if.ar_channel,
            "r": self.axil.read_if.r_channel,
        }
        ports[channel].set_pause_generator(generator)

    # -------------------------------------------------------------------------
    # Bus helpers. Each call is one full AXI-Lite transaction.
    # -------------------------------------------------------------------------
    async def write32(self, addr, value):
        """Write one 32-bit word (wstrb = 4'b1111)."""
        await self.axil.write_dword(addr, value)

    async def read32(self, addr):
        """Read one 32-bit word and return it as an int."""
        return await self.axil.read_dword(addr)

    async def write8(self, addr, value):
        """Write one byte, like a RISC-V sb. wstrb follows addr[1:0]."""
        await self.axil.write(addr, bytes([value & 0xFF]))

    # -------------------------------------------------------------------------
    # Serial helpers
    # -------------------------------------------------------------------------
    async def wait_clocks(self, n):
        for _ in range(n):
            await RisingEdge(self.dut.clk)


# =============================================================================
# Tests
# =============================================================================
@cocotb.test()
async def test_reset_idle(dut):
    """Smoke test: after reset, no READY/VALID is raised and uart_tx idles high."""
    tb = TB(dut)
    await tb.reset()
    await ReadOnly()

    for sig in ["awready", "wready", "arready", "rvalid", "bvalid"]:
        value = int(getattr(dut, f"s_axil_{sig}").value)
        assert value == 0, f"s_axil_{sig} should be 0 in idle, got {value}"


@cocotb.test()
async def test_stat_after_reset(dut):
    """Block A: read STAT right after reset; STAT_TX_EMPTY must be 1."""
    tb = TB(dut)
    await tb.reset()
    val = await tb.read32(STAT)
    assert val & STAT_TX_EMPTY, f"TX_empty should be 1, STAT={val:#x}"


@cocotb.test()
async def test_div_rw(dut):
    """
    Block A: DIV reads DEFAULT_DIV after reset; a full-word write reads back;
    a byte write (write8) only changes the addressed byte.
    """
    tb = TB(dut)
    await tb.reset()
    div = await tb.read32(DIV)
    assert div == DEFAULT_DIV, f"DIV should be DEFAULT_DIV, got {div}"

    await tb.write32(DIV, 0x1234)
    val = await tb.read32(DIV)
    assert val == 0x1234, f"DIV should be 0x1234, got {val}"

    await tb.write8(DIV+1, 0xAB)
    val = await tb.read32(DIV)
    assert val == 0xAB34, f"DIV high byte should be 0xAB, got {val:#x}"


# -----------------------------------------------------------------------------
# Block B tests: TX FIFO (your turn). Remove skip=True when you write the body.
# No transmitter yet, so nothing pops the FIFO: every byte written stays inside.
# -----------------------------------------------------------------------------
@cocotb.test()
async def test_tx_fifo_full(dut):
    """
    Block B: write TX_DEPTH bytes to TX_DATA; STAT must show TX_FULL=1, TX_EMPTY=0.
    Then write one more byte: the bus must still finish (no hang), TX_FULL stays 1.
    """
    tb = TB(dut)
    await tb.reset()

    for i in range (TX_DEPTH):
        await tb.write8(TX_DATA, i)

    stat = await tb.read32(STAT)
    assert stat & STAT_TX_FULL, f"TX full, STAT={stat:#x}"
    assert not (stat & STAT_TX_EMPTY), f"EMPTY={stat:#x}"

    print("After another write to TX")
    await tb.write8(TX_DATA, 0xFF)
    stat = await tb.read32(STAT)
    assert stat & STAT_TX_FULL, f"TX full + 1 write, STAT={stat:#x}"
    assert not (stat & STAT_TX_EMPTY), f"EMPTY={stat:#x}"


@cocotb.test()
async def test_tx_clear(dut):
    """
    Block B: write a few bytes, then write CTRL_CLR_TX to CTRL;
    STAT must show TX_EMPTY=1, TX_FULL=0.
    """
    tb = TB(dut)
    await tb.reset()

    for i in range(3):
        await tb.write8(TX_DATA, i+11)

    await tb.write32(CTRL, CTRL_CLR_TX)
    stat = await tb.read32(STAT)
    assert stat & STAT_TX_EMPTY, f"TX empty, STAT={stat:#x}"
    assert not (stat & STAT_TX_FULL), f"TX full, STAT={stat:#x}"


@cocotb.test()
async def test_tx_push_not_clear(dut):
    """
    Block B regression: write 0x48 ('H', bit 3 = 1) to TX_DATA;
    STAT must show TX_EMPTY=0 (a data byte must never clear the FIFO).
    """
    tb = TB(dut)
    await tb.reset()
    await tb.write8(TX_DATA, 0x48)
    stat = await tb.read32(STAT)
    assert not (stat & STAT_TX_EMPTY), f"TX not empty, STAT={stat:#x}"


# =============================================================================
# Block B edge-case and stress tests. Each one stays as a regression test.
# =============================================================================
def random_pause(seed, p=0.5):
    """Endless pause pattern: True (stall this cycle) with probability p."""
    rng = random.Random(seed)
    while True:
        yield rng.random() < p


@cocotb.test()
async def test_wstrb_wrong_lane(dut):
    """
    A1: write the right register, wrong byte lane.
    clr_tx bit sits in byte 1 (CTRL+1) and a data byte goes to TX_DATA+1.
    Neither may touch the TX FIFO.
    """
    tb = TB(dut)
    await tb.reset()

    await tb.write8(TX_DATA, 0x41)
    await tb.write8(CTRL + 1, 0x01)  # wstrb=0010, wdata[8]=1, wdata[0]=0
    stat = await tb.read32(STAT)
    assert not (stat & STAT_TX_EMPTY), f"CTRL byte-1 write cleared TX FIFO, STAT={stat:#x}"

    await tb.write32(CTRL, CTRL_CLR_TX)
    await tb.write8(TX_DATA + 1, 0x42)  # wstrb=0010: byte 0 not written
    stat = await tb.read32(STAT)
    assert stat & STAT_TX_EMPTY, f"TX_DATA byte-1 write pushed a byte, STAT={stat:#x}"


@cocotb.test()
async def test_ctrl_combo(dut):
    """
    A2: one CTRL write = clr_tx + irq_en (0x11). Both must take effect.
    """
    tb = TB(dut)
    await tb.reset()

    for i in range(5):
        await tb.write8(TX_DATA, i)
    await tb.write32(CTRL, CTRL_CLR_TX | CTRL_IRQ_EN)
    stat = await tb.read32(STAT)
    assert stat & STAT_TX_EMPTY, f"clr_tx lost in combo write, STAT={stat:#x}"
    assert stat & STAT_IRQ_EN, f"irq_en lost in combo write, STAT={stat:#x}"


@cocotb.test()
async def test_clear_then_refill(dut):
    """
    A3: overflow, clear, then refill to exactly full again.
    Stale pointers or a stuck full flag would show up here.
    """
    tb = TB(dut)
    await tb.reset()

    for rnd in range(3):
        for i in range(TX_DEPTH + 3):  # 3 extra bytes hit a full FIFO
            await tb.write8(TX_DATA, i)
        stat = await tb.read32(STAT)
        assert stat & STAT_TX_FULL, f"round {rnd}: not full, STAT={stat:#x}"
        await tb.write32(CTRL, CTRL_CLR_TX)
        stat = await tb.read32(STAT)
        assert stat & STAT_TX_EMPTY, f"round {rnd}: not empty after clear, STAT={stat:#x}"

        for i in range(TX_DEPTH - 1):
            await tb.write8(TX_DATA, i)
        stat = await tb.read32(STAT)
        assert not (stat & STAT_TX_FULL), f"round {rnd}: full one byte early, STAT={stat:#x}"
        await tb.write32(CTRL, CTRL_CLR_TX)


@cocotb.test()
async def test_random_backpressure(dut):
    """
    A4: every channel stalls at random (VALID late on AW/W/AR, READY late on B/R),
    so AW and W arrive in any order and responses are held back.
    A Python model counts FIFO occupancy; STAT must match it after every step.
    """
    tb = TB(dut)
    for ch, seed in zip(["aw", "w", "ar", "b", "r"], range(5)):
        tb.set_pause(ch, random_pause(seed))
    await tb.reset()

    rng = random.Random(42)
    count = 0
    for step in range(300):
        op = rng.choice(["push", "push", "push", "clear", "div"])
        if op == "push":
            await tb.write8(TX_DATA, rng.randrange(256))
            count = min(count + 1, TX_DEPTH)
        elif op == "clear":
            await tb.write32(CTRL, CTRL_CLR_TX)
            count = 0
        else:
            await tb.write8(DIV, rng.randrange(1, 256))

        stat = await tb.read32(STAT)
        assert bool(stat & STAT_TX_EMPTY) == (count == 0), f"step {step}: count={count} STAT={stat:#x}"
        assert bool(stat & STAT_TX_FULL) == (count == TX_DEPTH), f"step {step}: count={count} STAT={stat:#x}"


@cocotb.test()
async def test_write_starvation(dut):
    """
    A5: a flood of reads with AR always valid (several reads outstanding),
    plus one write issued at the same time.
    Spec: 'read has priority; a conflicting write waits a cycle'.
    The write must finish within a bounded time, not after the whole flood.
    """
    tb = TB(dut)
    await tb.reset()

    reads = [cocotb.start_soon(tb.read32(STAT)) for _ in range(40)]
    await RisingEdge(dut.clk)

    t0 = get_sim_time("ns")
    await with_timeout(tb.write32(DIV, 0x55), 5000, "ns")
    waited = (get_sim_time("ns") - t0) / 10  # 10 ns clock

    for r in reads:
        await r
    assert waited <= 10, f"write starved for {waited:.0f} cycles behind a read flood"


@cocotb.test()
async def test_read_flood_alone(dut):
    """
    A burst of reads with AR held valid and no write at all.
    Every read must complete; arbitration must never block AR when no write waits.
    """
    tb = TB(dut)
    await tb.reset()

    reads = [cocotb.start_soon(tb.read32(STAT)) for _ in range(40)]
    for r in reads:
        await with_timeout(r, 5000, "ns")


@cocotb.test()
async def test_write_flood_one_read(dut):
    """
    The mirror of test_write_starvation: a burst of writes plus one read.
    The read must also finish within a bounded time.
    """
    tb = TB(dut)
    await tb.reset()

    writes = [cocotb.start_soon(tb.write8(DIV, i)) for i in range(40)]
    await RisingEdge(dut.clk)

    t0 = get_sim_time("ns")
    await with_timeout(tb.read32(STAT), 5000, "ns")
    waited = (get_sim_time("ns") - t0) / 10

    for w in writes:
        await w
    assert waited <= 10, f"read starved for {waited:.0f} cycles behind a write flood"


# =============================================================================
# pytest entry point: builds the RTL with Verilator and runs the tests above
# =============================================================================
def test_axil_uart_runner():
    from cocotb_tools.runner import get_runner

    here = Path(__file__).resolve().parent
    repo = here.parents[2]

    runner = get_runner("verilator")
    runner.build(
        sources=[
            repo / "rtl/periph/sync_fifo.v",
            repo / "rtl/periph/axil_uart.v",
            here / "tb_axil_uart.v",
        ],
        hdl_toplevel="tb_axil_uart",
        parameters={
            "TX_DEPTH": TX_DEPTH,
            "RX_DEPTH": RX_DEPTH,
            "DEFAULT_DIV": DEFAULT_DIV,
        },
        build_dir=here / "sim_build",
        waves=True,
        always=True,
    )
    runner.test(
        hdl_toplevel="tb_axil_uart",
        test_module="test_axil_uart",
        test_dir=here,
        waves=True,
    )
