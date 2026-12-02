----------------------------------------------------------------------------------
-- Module Name: gps_tracker (Top-Level Wrapper)
-- Description:
--   This is the top-level VHDL module. It serves two critical purposes:
--   1. It exactly mimics the AXI-Lite memory map of the old HLS version so the 
--      Python deployment scripts don't have to change at all.
--   2. It instantiates our native, hand-written datapath (NCOs and Correlator)
--      and manages the AXI-Stream interface to feed data into the pipeline.
--
--   STAGE 3b: the epoch is two-phase. On ap_start the FSM first FILLS four
--   per-channel sample buffers from one 16,000-sample DMA burst (4 x 1ms windows,
--   one per satellite, each at its own code-phase offset into the same capture),
--   then PROCESSES 4,000 samples out of all four buffers simultaneously -- so all
--   four channels correlate concurrently on genuinely independent data. It then
--   triggers a 'dump' to save the accumulators, pulses 'ap_done' for the Zynq
--   processor, and stops until the processor clears it.
----------------------------------------------------------------------------------
library IEEE;
use IEEE.std_logic_1164.all;
use IEEE.numeric_std.all;

entity gps_tracker is
generic (
    -- FOUR-CHANNEL BUILD: still 12 bits (bits 9:8 = 2-bit channel select, bits 11:10
    -- reserved headroom) to match the existing 4K AXI-Lite address window already
    -- allocated to this IP in the Vivado block design (0x40000000-0x40000FFF) -- no
    -- IPI address-editor change is required.
    C_S_AXI_CONFIG_ADDR_WIDTH : INTEGER := 12;
    C_S_AXI_CONFIG_DATA_WIDTH : INTEGER := 32 );
port (
    ap_clk : IN STD_LOGIC;
    ap_rst_n : IN STD_LOGIC;
    sample_in_TDATA : IN STD_LOGIC_VECTOR (31 downto 0);
    sample_in_TVALID : IN STD_LOGIC;
    sample_in_TREADY : OUT STD_LOGIC;
    
    -- AXI Config Interface (Handles both config and status registers)
    s_axi_config_AWVALID : IN STD_LOGIC;
    s_axi_config_AWREADY : OUT STD_LOGIC;
    s_axi_config_AWADDR : IN STD_LOGIC_VECTOR (C_S_AXI_CONFIG_ADDR_WIDTH-1 downto 0);
    s_axi_config_WVALID : IN STD_LOGIC;
    s_axi_config_WREADY : OUT STD_LOGIC;
    s_axi_config_WDATA : IN STD_LOGIC_VECTOR (C_S_AXI_CONFIG_DATA_WIDTH-1 downto 0);
    s_axi_config_WSTRB : IN STD_LOGIC_VECTOR (C_S_AXI_CONFIG_DATA_WIDTH/8-1 downto 0);
    s_axi_config_ARVALID : IN STD_LOGIC;
    s_axi_config_ARREADY : OUT STD_LOGIC;
    s_axi_config_ARADDR : IN STD_LOGIC_VECTOR (C_S_AXI_CONFIG_ADDR_WIDTH-1 downto 0);
    s_axi_config_RVALID : OUT STD_LOGIC;
    s_axi_config_RREADY : IN STD_LOGIC;
    s_axi_config_RDATA : OUT STD_LOGIC_VECTOR (C_S_AXI_CONFIG_DATA_WIDTH-1 downto 0);
    s_axi_config_RRESP : OUT STD_LOGIC_VECTOR (1 downto 0);
    s_axi_config_BVALID : OUT STD_LOGIC;
    s_axi_config_BREADY : IN STD_LOGIC;
    s_axi_config_BRESP : OUT STD_LOGIC_VECTOR (1 downto 0);
    interrupt : OUT STD_LOGIC;

    -- MILESTONE 3: per-epoch and stream-complete interrupts.
    -- Spec, Operational Sequence steps 8 and 9:
    --   8. After each 1 ms epoch, PL latches correlator outputs to status
    --      registers and pulses IRQ_EPOCH.
    --   9. When DMA completes (TLAST), PL asserts IRQ_DONE and sets a
    --      completion flag.
    --
    -- These are genuinely distinct events in this architecture, roughly 4000
    -- cycles apart: irq_done fires when the DMA burst has been fully consumed
    -- into the four sample buffers (end of ST_FILL), irq_epoch fires when the
    -- correlators have finished processing that data (end of ST_PROC).
    --
    -- Both are single-cycle pulses. Each also sets a sticky, software-readable
    -- flag in the AXI register block (0x80) and irq_epoch increments a 16-bit
    -- counter (0x84), so the PS can verify interrupt behaviour by polling even
    -- where no interrupt handler is installed. That is what makes this testable
    -- under PYNQ Linux without UIO plumbing, as well as bare-metal via XScuGic.
    irq_epoch : OUT STD_LOGIC;
    irq_done  : OUT STD_LOGIC
);
end gps_tracker;

----------------------------------------------------------------------------------
-- THEORY OF OPERATION: System Integration & Memory Maps
--
-- What is AXI?
-- AXI (Advanced eXtensible Interface) is the standard bus protocol used by ARM
-- processors (like the Cortex-A9 inside the Zynq chip) to talk to the FPGA fabric.
-- 
-- 1. AXI-Lite (Memory Mapped):
--    This is used for configuration and status. The processor sees the FPGA as 
--    a block of RAM. 
--    - When the Python script says `tracker.write(0x10, prn)`, the AXI bus routes
--      that data to the exact register inside the `gps_tracker_config_s_axi` module.
--    - When the Python script says `tracker.read(0x30)`, the AXI bus retrieves
--      the `Ip_acc` value from the `gps_tracker_status_s_axi` module.
-- 
-- 2. AXI-Stream (Streaming Data):
--    This is used for high-speed, continuous data (like our antenna samples).
--    There are no addresses. Data flows from a DMA controller directly into 
--    `sample_in_TDATA` whenever `TVALID` is high. 
--
-- Why do we reuse the HLS AXI wrappers?
-- The HLS compiler automatically generated hundreds of lines of VHDL to handle the 
-- complex AXI-Lite handshaking protocol (AWVALID, WREADY, BRESP, etc.). Instead of 
-- re-writing that tedious logic by hand, we instantiate the exact same wrappers 
-- HLS generated. This guarantees that our hand-written DSP pipeline is 100% 
-- plug-and-play compatible with the existing Python deployment scripts!
----------------------------------------------------------------------------------
architecture rtl of gps_tracker is

    -- AXI Config Signals
    signal ap_start : std_logic;
    signal ap_done  : std_logic;
    signal ap_idle  : std_logic;
    signal ap_ready : std_logic;
    
    -- FOUR-CHANNEL BUILD: config/status signals quadrupled in width.
    -- Convention: channel N occupies bits [8*(N+1)-1:8*N] (prn) or [32*(N+1)-1:32*N]
    -- (everything else), matching gps_tracker_config_s_axi.vhd's wchan/rchan banking
    -- on address bits 9:8.
    signal prn                : std_logic_vector(31 downto 0);
    signal carrier_step       : std_logic_vector(127 downto 0);
    signal carrier_phase_init : std_logic_vector(127 downto 0);
    signal code_phase_init    : std_logic_vector(127 downto 0);
    signal code_step          : std_logic_vector(127 downto 0);
    
    -- AXI Status Signals
    signal Ie_acc, Qe_acc : std_logic_vector(127 downto 0);
    signal Ip_acc, Qp_acc : std_logic_vector(127 downto 0);
    signal Il_acc, Ql_acc : std_logic_vector(127 downto 0);
    signal final_carrier_phase : std_logic_vector(127 downto 0);
    signal final_code_phase    : std_logic_vector(127 downto 0);
    
    -- STAGE 3b: per-channel sample buffers.
    -- One 1 ms window per channel (4000 samples x 16 bits: I in 7:0, Q in 15:8).
    -- 4000 x 16 = 64 Kbit per channel => 2 x RAMB36 per channel, 8 tiles added.
    type sample_buf_t is array (0 to 3999) of std_logic_vector(15 downto 0);
    signal buf0, buf1, buf2, buf3 : sample_buf_t;
    signal buf0_q, buf1_q, buf2_q, buf3_q : std_logic_vector(15 downto 0);

    -- Datapath Signals
    -- STAGE 3b: I_raw/Q_raw are now PER CHANNEL, sourced from that channel's own
    -- buffer, not from the shared AXI-Stream word. process_en/epoch_dump/load_phases
    -- remain shared and remain contiguous over exactly 4000 samples during ST_PROC --
    -- deliberately, so the correlator's tuned pipeline timing (the epoch_dump-at-3996
    -- "GAP 1 FIX", and the 2-cycle raw-sample delay "GAP 3 FIX") is bit-for-bit the
    -- same as the hardware-verified Stage 3a build. The correlator pipeline is
    -- free-running (only its stage-4 accumulator is en-gated), so a 1-in-4
    -- time-interleave would have broken that alignment; buffering does not.
    signal I_raw_0, Q_raw_0 : signed(7 downto 0);
    signal I_raw_1, Q_raw_1 : signed(7 downto 0);
    signal I_raw_2, Q_raw_2 : signed(7 downto 0);
    signal I_raw_3, Q_raw_3 : signed(7 downto 0);
    signal sin_val_slv_0, cos_val_slv_0 : std_logic_vector(15 downto 0);
    signal sin_val_0, cos_val_0 : signed(15 downto 0);
    signal code_e_0, code_p_0, code_l_0 : signed(7 downto 0);
    signal sin_val_slv_1, cos_val_slv_1 : std_logic_vector(15 downto 0);
    signal sin_val_1, cos_val_1 : signed(15 downto 0);
    signal code_e_1, code_p_1, code_l_1 : signed(7 downto 0);
    signal sin_val_slv_2, cos_val_slv_2 : std_logic_vector(15 downto 0);
    signal sin_val_2, cos_val_2 : signed(15 downto 0);
    signal code_e_2, code_p_2, code_l_2 : signed(7 downto 0);
    signal sin_val_slv_3, cos_val_slv_3 : std_logic_vector(15 downto 0);
    signal sin_val_3, cos_val_3 : signed(15 downto 0);
    signal code_e_3, code_p_3, code_l_3 : signed(7 downto 0);
    
    signal Ie_acc_s0, Qe_acc_s0 : signed(31 downto 0);
    signal Ip_acc_s0, Qp_acc_s0 : signed(31 downto 0);
    signal Il_acc_s0, Ql_acc_s0 : signed(31 downto 0);
    signal Ie_acc_s1, Qe_acc_s1 : signed(31 downto 0);
    signal Ip_acc_s1, Qp_acc_s1 : signed(31 downto 0);
    signal Il_acc_s1, Ql_acc_s1 : signed(31 downto 0);
    signal Ie_acc_s2, Qe_acc_s2 : signed(31 downto 0);
    signal Ip_acc_s2, Qp_acc_s2 : signed(31 downto 0);
    signal Il_acc_s2, Ql_acc_s2 : signed(31 downto 0);
    signal Ie_acc_s3, Qe_acc_s3 : signed(31 downto 0);
    signal Ip_acc_s3, Qp_acc_s3 : signed(31 downto 0);
    signal Il_acc_s3, Ql_acc_s3 : signed(31 downto 0);

    -- Per-channel AXI-Stream readiness. All four are driven by the one shared epoch
    -- FSM, so chan0_ready..chan3_ready are always equal -- but TREADY is still built as
    -- the explicit AND of all four, per the locked design decision.
    signal chan0_ready, chan1_ready, chan2_ready, chan3_ready : std_logic;
    
    -- Control Logic
    -- STAGE 3b: two-phase epoch. ST_FILL accepts 4 x 4000 samples from one DMA burst
    -- and demuxes them into the four buffers; ST_PROC then replays 4000 samples from
    -- all four buffers simultaneously, so all four channels correlate concurrently.
    type state_t is (ST_IDLE, ST_FILL, ST_PREFETCH, ST_PROC);
    signal state : state_t;
    signal fill_addr : unsigned(11 downto 0); -- 0..3999 within the current window
    signal fill_ch   : unsigned(1 downto 0);  -- which channel's window is arriving
    signal rd_addr   : unsigned(11 downto 0); -- buffer read address (leads proc_cnt by 1)
    signal proc_cnt  : unsigned(11 downto 0); -- To count 4000 processed samples
    signal load_phases : std_logic;
    signal process_en : std_logic;
    signal epoch_dump : std_logic;

    component gps_tracker_config_s_axi is
    generic (
        C_S_AXI_ADDR_WIDTH : INTEGER;
        C_S_AXI_DATA_WIDTH : INTEGER);
    port (
        AWVALID : IN STD_LOGIC;
        AWREADY : OUT STD_LOGIC;
        AWADDR : IN STD_LOGIC_VECTOR (C_S_AXI_ADDR_WIDTH-1 downto 0);
        WVALID : IN STD_LOGIC;
        WREADY : OUT STD_LOGIC;
        WDATA : IN STD_LOGIC_VECTOR (C_S_AXI_DATA_WIDTH-1 downto 0);
        WSTRB : IN STD_LOGIC_VECTOR (C_S_AXI_DATA_WIDTH/8-1 downto 0);
        ARVALID : IN STD_LOGIC;
        ARREADY : OUT STD_LOGIC;
        ARADDR : IN STD_LOGIC_VECTOR (C_S_AXI_ADDR_WIDTH-1 downto 0);
        RVALID : OUT STD_LOGIC;
        RREADY : IN STD_LOGIC;
        RDATA : OUT STD_LOGIC_VECTOR (C_S_AXI_DATA_WIDTH-1 downto 0);
        RRESP : OUT STD_LOGIC_VECTOR (1 downto 0);
        BVALID : OUT STD_LOGIC;
        BREADY : IN STD_LOGIC;
        BRESP : OUT STD_LOGIC_VECTOR (1 downto 0);
        ACLK : IN STD_LOGIC;
        ARESET : IN STD_LOGIC;
        ACLK_EN : IN STD_LOGIC;
        ap_start : OUT STD_LOGIC;
        interrupt : OUT STD_LOGIC;
        ap_ready : IN STD_LOGIC;
        ap_done : IN STD_LOGIC;
        ap_idle : IN STD_LOGIC;
        -- MILESTONE 3: single-cycle pulses that set the sticky IRQ flags at 0x80
        -- and advance the epoch counter at 0x84.
        epoch_pulse : IN STD_LOGIC;
        stream_done_pulse : IN STD_LOGIC;
        prn : OUT STD_LOGIC_VECTOR (31 downto 0);
        carrier_step : OUT STD_LOGIC_VECTOR (127 downto 0);
        carrier_phase_init : OUT STD_LOGIC_VECTOR (127 downto 0);
        code_phase_init : OUT STD_LOGIC_VECTOR (127 downto 0);
        code_step : OUT STD_LOGIC_VECTOR (127 downto 0);
        Ie_acc : IN STD_LOGIC_VECTOR (127 downto 0);
        Qe_acc : IN STD_LOGIC_VECTOR (127 downto 0);
        Ip_acc : IN STD_LOGIC_VECTOR (127 downto 0);
        Qp_acc : IN STD_LOGIC_VECTOR (127 downto 0);
        Il_acc : IN STD_LOGIC_VECTOR (127 downto 0);
        Ql_acc : IN STD_LOGIC_VECTOR (127 downto 0);
        final_carrier_phase : IN STD_LOGIC_VECTOR (127 downto 0);
        final_code_phase : IN STD_LOGIC_VECTOR (127 downto 0) );
    end component;

    component carrier_nco
        port (
            clk, rst_n, en, load : in std_logic;
            step, phase_init : in std_logic_vector(31 downto 0);
            sin_out, cos_out : out std_logic_vector(15 downto 0);
            phase_out : out std_logic_vector(31 downto 0)
        );
    end component;
    
    component code_nco
        port (
            clk, rst_n, en, load : in std_logic;
            prn : in std_logic_vector(4 downto 0);
            step, phase_init : in std_logic_vector(31 downto 0);
            code_e, code_p, code_l : out signed(7 downto 0);
            phase_out : out std_logic_vector(31 downto 0)
        );
    end component;
    
    component correlator
        port (
            clk, rst_n, en, dump : in std_logic;
            I_raw, Q_raw : in signed(7 downto 0);
            sin_val, cos_val : in signed(15 downto 0);
            code_e, code_p, code_l : in signed(7 downto 0);
            Ie_acc, Qe_acc, Ip_acc, Qp_acc, Il_acc, Ql_acc : out signed(31 downto 0)
        );
    end component;

    signal areset_p : std_logic;

    -- MILESTONE 3 interrupts. irq_done_i is a registered single-cycle pulse raised
    -- when the DMA burst has been fully absorbed into the four sample buffers.
    -- irq_epoch is driven directly from ap_done, which is already a single-cycle
    -- pulse at the end of ST_PROC -- exactly "after each 1 ms epoch" in the spec.
    signal irq_done_i : std_logic := '0';
begin

    areset_p <= not ap_rst_n;

    -- Drive the two interrupt pins. Both are single-cycle pulses in the ap_clk
    -- domain; the PS-side GIC is edge-sensitive on IRQ_F2P, so a pulse is correct
    -- and a level would need explicit software acknowledgement to deassert.
    irq_epoch <= ap_done;
    irq_done  <= irq_done_i;
    
    -- AXI Config Instance (Handles both Config and Status)
    config_inst : gps_tracker_config_s_axi
    generic map ( C_S_AXI_ADDR_WIDTH => C_S_AXI_CONFIG_ADDR_WIDTH, C_S_AXI_DATA_WIDTH => C_S_AXI_CONFIG_DATA_WIDTH )
    port map (
        AWVALID => s_axi_config_AWVALID, AWREADY => s_axi_config_AWREADY, AWADDR => s_axi_config_AWADDR,
        WVALID => s_axi_config_WVALID, WREADY => s_axi_config_WREADY, WDATA => s_axi_config_WDATA, WSTRB => s_axi_config_WSTRB,
        ARVALID => s_axi_config_ARVALID, ARREADY => s_axi_config_ARREADY, ARADDR => s_axi_config_ARADDR,
        RVALID => s_axi_config_RVALID, RREADY => s_axi_config_RREADY, RDATA => s_axi_config_RDATA,
        RRESP => s_axi_config_RRESP, BVALID => s_axi_config_BVALID, BREADY => s_axi_config_BREADY, BRESP => s_axi_config_BRESP,
        ACLK => ap_clk, ARESET => areset_p, ACLK_EN => '1',
        ap_start => ap_start, interrupt => interrupt,
        ap_ready => ap_ready, ap_done => ap_done, ap_idle => ap_idle,
        epoch_pulse => ap_done, stream_done_pulse => irq_done_i,
        prn => prn, carrier_step => carrier_step, carrier_phase_init => carrier_phase_init,
        code_phase_init => code_phase_init, code_step => code_step,
        Ie_acc => Ie_acc, Qe_acc => Qe_acc,
        Ip_acc => Ip_acc, Qp_acc => Qp_acc,
        Il_acc => Il_acc, Ql_acc => Ql_acc,
        final_carrier_phase => final_carrier_phase,
        final_code_phase => final_code_phase
    );

    -- FOUR-CHANNEL BUILD: pack ch0 into bits 31:0, ch1 into 63:32, ch2 into 95:64,
    -- ch3 into 127:96 (each 32-bit accumulator field, per channel).
    Ie_acc <= std_logic_vector(Ie_acc_s3) & std_logic_vector(Ie_acc_s2) & std_logic_vector(Ie_acc_s1) & std_logic_vector(Ie_acc_s0);
    Qe_acc <= std_logic_vector(Qe_acc_s3) & std_logic_vector(Qe_acc_s2) & std_logic_vector(Qe_acc_s1) & std_logic_vector(Qe_acc_s0);
    Ip_acc <= std_logic_vector(Ip_acc_s3) & std_logic_vector(Ip_acc_s2) & std_logic_vector(Ip_acc_s1) & std_logic_vector(Ip_acc_s0);
    Qp_acc <= std_logic_vector(Qp_acc_s3) & std_logic_vector(Qp_acc_s2) & std_logic_vector(Qp_acc_s1) & std_logic_vector(Qp_acc_s0);
    Il_acc <= std_logic_vector(Il_acc_s3) & std_logic_vector(Il_acc_s2) & std_logic_vector(Il_acc_s1) & std_logic_vector(Il_acc_s0);
    Ql_acc <= std_logic_vector(Ql_acc_s3) & std_logic_vector(Ql_acc_s2) & std_logic_vector(Ql_acc_s1) & std_logic_vector(Ql_acc_s0);

    -- Unpack buffered IQ data, per channel.
    -- The PocketSDR data packs I in the lower byte, Q in the upper byte.
    -- STAGE 3b: each channel reads its OWN buffered window, so the four channels
    -- see four different code-phase-offset windows of the same RF capture.
    I_raw_0 <= signed(buf0_q(7 downto 0));   Q_raw_0 <= signed(buf0_q(15 downto 8));
    I_raw_1 <= signed(buf1_q(7 downto 0));   Q_raw_1 <= signed(buf1_q(15 downto 8));
    I_raw_2 <= signed(buf2_q(7 downto 0));   Q_raw_2 <= signed(buf2_q(15 downto 8));
    I_raw_3 <= signed(buf3_q(7 downto 0));   Q_raw_3 <= signed(buf3_q(15 downto 8));

    --------------------------------------------------------------------------------
    -- STAGE 3b: Sample buffer write (demux) and read.
    -- Write: during ST_FILL, incoming samples are steered to buffer fill_ch. The PS
    -- sends the four windows back to back, so fill_ch advances every 4000 samples.
    -- Read: unconditional synchronous read of all four buffers at rd_addr. This is
    -- the standard simple-dual-port inference template -- Vivado maps each buffer to
    -- block RAM (2 x RAMB36 each). Read and write never occur in the same state, so
    -- there is no collision behaviour to reason about.
    --------------------------------------------------------------------------------
    process(ap_clk)
    begin
        if rising_edge(ap_clk) then
            if state = ST_FILL and sample_in_TVALID = '1' then
                case fill_ch is
                    when "00"   => buf0(to_integer(fill_addr)) <= sample_in_TDATA(15 downto 0);
                    when "01"   => buf1(to_integer(fill_addr)) <= sample_in_TDATA(15 downto 0);
                    when "10"   => buf2(to_integer(fill_addr)) <= sample_in_TDATA(15 downto 0);
                    when others => buf3(to_integer(fill_addr)) <= sample_in_TDATA(15 downto 0);
                end case;
            end if;

            buf0_q <= buf0(to_integer(rd_addr));
            buf1_q <= buf1(to_integer(rd_addr));
            buf2_q <= buf2(to_integer(rd_addr));
            buf3_q <= buf3(to_integer(rd_addr));
        end if;
    end process;
    
    -- Cast carrier NCO outputs (per channel)
    sin_val_0 <= signed(sin_val_slv_0);
    cos_val_0 <= signed(cos_val_slv_0);
    sin_val_1 <= signed(sin_val_slv_1);
    cos_val_1 <= signed(cos_val_slv_1);
    sin_val_2 <= signed(sin_val_slv_2);
    cos_val_2 <= signed(cos_val_slv_2);
    sin_val_3 <= signed(sin_val_slv_3);
    cos_val_3 <= signed(cos_val_slv_3);
    
    --------------------------------------------------------------------------------
    -- Main Processing Control State Machine
    -- This orchestrates the pipeline. It waits for 'ap_start' from the AXI config,
    -- then processes exactly 4,000 valid samples, then pulses 'ap_done'.
    --------------------------------------------------------------------------------
    process(ap_clk)
    begin
        if rising_edge(ap_clk) then
            if ap_rst_n = '0' then
                state <= ST_IDLE;
                fill_addr <= (others => '0');
                fill_ch   <= (others => '0');
                rd_addr   <= (others => '0');
                proc_cnt  <= (others => '0');
                ap_done <= '0';
                load_phases <= '0';
                irq_done_i <= '0';
            else
                ap_done <= '0'; -- default pulse: off
                load_phases <= '0';
                irq_done_i <= '0'; -- default pulse: off

                case state is

                    when ST_IDLE =>
                        -- Wait for the Zynq processor to start a new epoch.
                        if ap_start = '1' then
                            state <= ST_FILL;
                            fill_addr <= (others => '0');
                            fill_ch   <= (others => '0');
                            rd_addr   <= (others => '0');
                        end if;

                    when ST_FILL =>
                        -- Accept 4 x 4000 samples from the single DMA burst and demux
                        -- them into the four per-channel buffers.
                        if sample_in_TVALID = '1' then
                            if fill_addr = 3999 then
                                fill_addr <= (others => '0');
                                if fill_ch = 3 then
                                    -- All four windows buffered. rd_addr is already 0,
                                    -- so this cycle presents buffer address 0.
                                    state <= ST_PREFETCH;
                                    -- ALIGNMENT FIX (2026-09-05): assert load_phases HERE, so it
                                    -- is high during ST_PREFETCH -- one cycle BEFORE the first
                                    -- process_en. It was previously asserted inside ST_PREFETCH,
                                    -- which made it coincide with the first process_en cycle.
                                    --
                                    -- Why that was wrong: in carrier_nco/code_nco, 'load' has
                                    -- priority over 'en', and phase_reg is a register. With load
                                    -- and en high together, phase_reg still holds the PREVIOUS
                                    -- epoch's value during that cycle and only becomes phase_init
                                    -- on the next one -- so sample 0 was wiped off with a stale
                                    -- phase and the replica ran one sample-step behind for the
                                    -- whole epoch. Measured as a uniform -1 sample code-phase
                                    -- offset on all four channels at epoch 0.
                                    --
                                    -- It also cost one NCO increment per epoch (3999 instead of
                                    -- Stage 3a's 4000), which broke the PS-side "+1 step" carrier
                                    -- phase readback compensation (M2 main.c FIX 1) and made the
                                    -- error accumulate from epoch 1 onward.
                                    --
                                    -- Stage 3a asserted load_phases on the ap_start cycle, when
                                    -- process_en (= running AND TVALID) was still 0 because the
                                    -- DMA had not yet delivered its first beat. ST_PREFETCH is
                                    -- the exact structural equivalent of that dead cycle.
                                    load_phases <= '1';
                                    -- MILESTONE 3: the DMA burst is now fully absorbed --
                                    -- this cycle accepted the 16000th and final sample, so
                                    -- the AXI-Stream transfer is complete. Spec step 9.
                                    -- Deliberately NOT derived from sample_in_TLAST: this IP's
                                    -- stream interface is 3-signal (TDATA/TVALID/TREADY) and
                                    -- adding a TLAST port would force a block-design change.
                                    -- The burst length is fixed and known (4 x 4000 samples),
                                    -- so end-of-fill and TLAST are the same instant here.
                                    irq_done_i <= '1';
                                else
                                    fill_ch <= fill_ch + 1;
                                end if;
                            else
                                fill_addr <= fill_addr + 1;
                            end if;
                        end if;

                    when ST_PREFETCH =>
                        -- One cycle to cover the buffers' 1-cycle read latency: address 0
                        -- was presented last cycle, so buf*_q is valid as ST_PROC begins.
                        rd_addr  <= to_unsigned(1, rd_addr'length);
                        proc_cnt <= (others => '0');
                        -- load_phases is NOT asserted here. It was set on the ST_FILL exit
                        -- cycle, so it is already high THROUGHOUT this state and falls back to
                        -- its default '0' as ST_PROC begins. That gives the NCOs a full cycle
                        -- with load=1 and en=0 to commit phase_init, so the very first
                        -- correlated sample sees the new phase. See the ALIGNMENT FIX note in
                        -- ST_FILL above. Do not move this assignment back into this state.
                        state <= ST_PROC;

                    when ST_PROC =>
                        -- Replay 4000 samples from all four buffers at once. process_en is
                        -- contiguous here (no TVALID dependence -- the data is local), which
                        -- is what preserves the correlator's tuned pipeline timing.
                        if proc_cnt = 3999 then
                            proc_cnt <= (others => '0');
                            ap_done <= '1'; -- Tell the AXI status slave to latch the data
                            state <= ST_IDLE;
                        else
                            proc_cnt <= proc_cnt + 1;
                            if rd_addr < 3999 then
                                rd_addr <= rd_addr + 1;
                            end if;
                        end if;

                end case;
            end if;
        end if;
    end process;

    -- STAGE 3b: the pipeline is enabled for exactly the 4000 cycles of ST_PROC.
    -- Sample data now comes from the buffers, so there is no TVALID term.
    process_en <= '1' when state = ST_PROC else '0';

    -- The epoch dump signal tells the correlator to latch its accumulators to the outputs
    -- GAP 1 FIX: The correlator has a 3-cycle pipeline latency. If we dump at 3999, we
    -- miss the last 3 samples. By asserting dump at 3996, the dump signal propagates
    -- through the pipeline and latches the accumulator right as the 3999th sample arrives.
    -- UNCHANGED from Stage 3a: process_en is contiguous across proc_cnt 0..3999, so this
    -- constant carries over exactly.
    epoch_dump <= '1' when state = ST_PROC and proc_cnt = 3996 else '0';

    -- AXI handshake signals for the auto-generated HLS wrappers
    ap_ready <= '1' when state = ST_IDLE else '0';
    ap_idle  <= '1' when state = ST_IDLE else '0';

    -- TREADY is the explicit AND of all four channels' readiness. The IP accepts stream
    -- data only while filling; during ST_PROC it is correlating out of its own buffers
    -- and backpressures the DMA.
    chan0_ready <= '1' when state = ST_FILL else '0';
    chan1_ready <= '1' when state = ST_FILL else '0';
    chan2_ready <= '1' when state = ST_FILL else '0';
    chan3_ready <= '1' when state = ST_FILL else '0';
    sample_in_TREADY <= chan0_ready and chan1_ready and chan2_ready and chan3_ready;

    --------------------------------------------------------------------------------
    -- Datapath Instances
    -- Here we wire up all of our hand-written DSP blocks!
    -- STAGE 3b: the correlator instantiation is replicated four times (chan0..chan3).
    -- Each channel now receives its OWN buffered sample window (I_raw_N/Q_raw_N) as well
    -- as its own NCOs (different PRN/carrier-step/code-phase) and its own correlator
    -- accumulators. process_en/epoch_dump/load_phases remain shared because all four
    -- buffers are replayed in lockstep -- that is what keeps the correlator's tuned
    -- pipeline timing identical to the hardware-verified Stage 3a build.
    --------------------------------------------------------------------------------
    nco_c_ch0 : carrier_nco port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, load => load_phases,
        step => carrier_step(31 downto 0), phase_init => carrier_phase_init(31 downto 0),
        sin_out => sin_val_slv_0, cos_out => cos_val_slv_0, phase_out => final_carrier_phase(31 downto 0)
    );

    nco_code_ch0 : code_nco port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, load => load_phases,
        prn => prn(4 downto 0), step => code_step(31 downto 0), phase_init => code_phase_init(31 downto 0),
        code_e => code_e_0, code_p => code_p_0, code_l => code_l_0, phase_out => final_code_phase(31 downto 0)
    );

    corr_ch0 : correlator port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, dump => epoch_dump,
        I_raw => I_raw_0, Q_raw => Q_raw_0, sin_val => sin_val_0, cos_val => cos_val_0,
        code_e => code_e_0, code_p => code_p_0, code_l => code_l_0,
        Ie_acc => Ie_acc_s0, Qe_acc => Qe_acc_s0, Ip_acc => Ip_acc_s0, Qp_acc => Qp_acc_s0, Il_acc => Il_acc_s0, Ql_acc => Ql_acc_s0
    );

    nco_c_ch1 : carrier_nco port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, load => load_phases,
        step => carrier_step(63 downto 32), phase_init => carrier_phase_init(63 downto 32),
        sin_out => sin_val_slv_1, cos_out => cos_val_slv_1, phase_out => final_carrier_phase(63 downto 32)
    );

    nco_code_ch1 : code_nco port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, load => load_phases,
        prn => prn(12 downto 8), step => code_step(63 downto 32), phase_init => code_phase_init(63 downto 32),
        code_e => code_e_1, code_p => code_p_1, code_l => code_l_1, phase_out => final_code_phase(63 downto 32)
    );

    corr_ch1 : correlator port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, dump => epoch_dump,
        I_raw => I_raw_1, Q_raw => Q_raw_1, sin_val => sin_val_1, cos_val => cos_val_1,
        code_e => code_e_1, code_p => code_p_1, code_l => code_l_1,
        Ie_acc => Ie_acc_s1, Qe_acc => Qe_acc_s1, Ip_acc => Ip_acc_s1, Qp_acc => Qp_acc_s1, Il_acc => Il_acc_s1, Ql_acc => Ql_acc_s1
    );

    nco_c_ch2 : carrier_nco port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, load => load_phases,
        step => carrier_step(95 downto 64), phase_init => carrier_phase_init(95 downto 64),
        sin_out => sin_val_slv_2, cos_out => cos_val_slv_2, phase_out => final_carrier_phase(95 downto 64)
    );

    nco_code_ch2 : code_nco port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, load => load_phases,
        prn => prn(20 downto 16), step => code_step(95 downto 64), phase_init => code_phase_init(95 downto 64),
        code_e => code_e_2, code_p => code_p_2, code_l => code_l_2, phase_out => final_code_phase(95 downto 64)
    );

    corr_ch2 : correlator port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, dump => epoch_dump,
        I_raw => I_raw_2, Q_raw => Q_raw_2, sin_val => sin_val_2, cos_val => cos_val_2,
        code_e => code_e_2, code_p => code_p_2, code_l => code_l_2,
        Ie_acc => Ie_acc_s2, Qe_acc => Qe_acc_s2, Ip_acc => Ip_acc_s2, Qp_acc => Qp_acc_s2, Il_acc => Il_acc_s2, Ql_acc => Ql_acc_s2
    );

    nco_c_ch3 : carrier_nco port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, load => load_phases,
        step => carrier_step(127 downto 96), phase_init => carrier_phase_init(127 downto 96),
        sin_out => sin_val_slv_3, cos_out => cos_val_slv_3, phase_out => final_carrier_phase(127 downto 96)
    );

    nco_code_ch3 : code_nco port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, load => load_phases,
        prn => prn(28 downto 24), step => code_step(127 downto 96), phase_init => code_phase_init(127 downto 96),
        code_e => code_e_3, code_p => code_p_3, code_l => code_l_3, phase_out => final_code_phase(127 downto 96)
    );

    corr_ch3 : correlator port map(
        clk => ap_clk, rst_n => ap_rst_n, en => process_en, dump => epoch_dump,
        I_raw => I_raw_3, Q_raw => Q_raw_3, sin_val => sin_val_3, cos_val => cos_val_3,
        code_e => code_e_3, code_p => code_p_3, code_l => code_l_3,
        Ie_acc => Ie_acc_s3, Qe_acc => Qe_acc_s3, Ip_acc => Ip_acc_s3, Qp_acc => Qp_acc_s3, Il_acc => Il_acc_s3, Ql_acc => Ql_acc_s3
    );

end rtl;
 
