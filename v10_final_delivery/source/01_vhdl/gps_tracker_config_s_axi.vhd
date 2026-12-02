-- ==============================================================
-- Vitis HLS - High-Level Synthesis from C, C++ and OpenCL v2023.2 (64-bit)
-- Tool Version Limit: 2023.10
-- Copyright 1986-2022 Xilinx, Inc. All Rights Reserved.
-- Copyright 2022-2023 Advanced Micro Devices, Inc. All Rights Reserved.
-- 
-- ==============================================================
library IEEE;
use IEEE.STD_LOGIC_1164.all;
use IEEE.NUMERIC_STD.all;

entity gps_tracker_config_s_axi is
generic (
    C_S_AXI_ADDR_WIDTH    : INTEGER := 8;
    C_S_AXI_DATA_WIDTH    : INTEGER := 32);
port (
    ACLK                  :in   STD_LOGIC;
    ARESET                :in   STD_LOGIC;
    ACLK_EN               :in   STD_LOGIC;
    AWADDR                :in   STD_LOGIC_VECTOR(C_S_AXI_ADDR_WIDTH-1 downto 0);
    AWVALID               :in   STD_LOGIC;
    AWREADY               :out  STD_LOGIC;
    WDATA                 :in   STD_LOGIC_VECTOR(C_S_AXI_DATA_WIDTH-1 downto 0);
    WSTRB                 :in   STD_LOGIC_VECTOR(C_S_AXI_DATA_WIDTH/8-1 downto 0);
    WVALID                :in   STD_LOGIC;
    WREADY                :out  STD_LOGIC;
    BRESP                 :out  STD_LOGIC_VECTOR(1 downto 0);
    BVALID                :out  STD_LOGIC;
    BREADY                :in   STD_LOGIC;
    ARADDR                :in   STD_LOGIC_VECTOR(C_S_AXI_ADDR_WIDTH-1 downto 0);
    ARVALID               :in   STD_LOGIC;
    ARREADY               :out  STD_LOGIC;
    RDATA                 :out  STD_LOGIC_VECTOR(C_S_AXI_DATA_WIDTH-1 downto 0);
    RRESP                 :out  STD_LOGIC_VECTOR(1 downto 0);
    RVALID                :out  STD_LOGIC;
    RREADY                :in   STD_LOGIC;
    interrupt             :out  STD_LOGIC;
    -- FOUR-CHANNEL BUILD: every per-channel register below is now quadrupled in width.
    -- Convention: channel N occupies bits [8*(N+1)-1 : 8*N] (prn) or [32*(N+1)-1 : 32*N]
    -- (everything else), N=0..3. Channel select on the AXI-Lite side is address bits 9:8
    -- (0x000=ch0, 0x100=ch1, 0x200=ch2, 0x300=ch3) -- see wchan/rchan below. Still a
    -- BROADCAST proving step: all 4 channels see the same incoming AXI-Stream sample data
    -- (see gps_tracker.vhd) -- genuinely independent per-channel sample feeds (each
    -- satellite's own code-phase-offset window into the raw capture) are a separate,
    -- deferred integration step, not part of this build.
    prn                   :out  STD_LOGIC_VECTOR(31 downto 0);   -- ch0=7:0, ch1=15:8, ch2=23:16, ch3=31:24
    carrier_step          :out  STD_LOGIC_VECTOR(127 downto 0);  -- ch0=31:0, ch1=63:32, ch2=95:64, ch3=127:96
    carrier_phase_init    :out  STD_LOGIC_VECTOR(127 downto 0);
    code_phase_init       :out  STD_LOGIC_VECTOR(127 downto 0);
    code_step             :out  STD_LOGIC_VECTOR(127 downto 0);
    ap_start              :out  STD_LOGIC;
    -- MILESTONE 3: single-cycle pulses from the tracker FSM.
    --   epoch_pulse       -- end of ST_PROC, one 1 ms epoch completed
    --   stream_done_pulse -- end of ST_FILL, DMA burst fully absorbed
    epoch_pulse           :in   STD_LOGIC;
    stream_done_pulse     :in   STD_LOGIC;
    ap_done               :in   STD_LOGIC;
    ap_ready              :in   STD_LOGIC;
    ap_idle               :in   STD_LOGIC;
    Ie_acc                :in   STD_LOGIC_VECTOR(127 downto 0);
    Qe_acc                :in   STD_LOGIC_VECTOR(127 downto 0);
    Ip_acc                :in   STD_LOGIC_VECTOR(127 downto 0);
    Qp_acc                :in   STD_LOGIC_VECTOR(127 downto 0);
    Il_acc                :in   STD_LOGIC_VECTOR(127 downto 0);
    Ql_acc                :in   STD_LOGIC_VECTOR(127 downto 0);
    final_carrier_phase   :in   STD_LOGIC_VECTOR(127 downto 0);
    final_code_phase      :in   STD_LOGIC_VECTOR(127 downto 0)
);
end entity gps_tracker_config_s_axi;

-- ------------------------Address Info-------------------
-- Protocol Used: ap_ctrl_hs
--
-- 0x00 : Control signals
--        bit 0  - ap_start (Read/Write/COH)
--        bit 1  - ap_done (Read/COR)
--        bit 2  - ap_idle (Read)
--        bit 3  - ap_ready (Read/COR)
--        bit 7  - auto_restart (Read/Write)
--        bit 9  - interrupt (Read)
--        others - reserved
-- 0x04 : Global Interrupt Enable Register
--        bit 0  - Global Interrupt Enable (Read/Write)
--        others - reserved
-- 0x08 : IP Interrupt Enable Register (Read/Write)
--        bit 0 - enable ap_done interrupt (Read/Write)
--        bit 1 - enable ap_ready interrupt (Read/Write)
--        others - reserved
-- 0x0c : IP Interrupt Status Register (Read/TOW)
--        bit 0 - ap_done (Read/TOW)
--        bit 1 - ap_ready (Read/TOW)
--        others - reserved
-- 0x10 : Data signal of prn
--        bit 7~0 - prn[7:0] (Read/Write)
--        others  - reserved
-- 0x14 : reserved
-- 0x18 : Data signal of carrier_step
--        bit 31~0 - carrier_step[31:0] (Read/Write)
-- 0x1c : reserved
-- 0x20 : Data signal of carrier_phase_init
--        bit 31~0 - carrier_phase_init[31:0] (Read/Write)
-- 0x24 : reserved
-- 0x28 : Data signal of code_phase_init
--        bit 31~0 - code_phase_init[31:0] (Read/Write)
-- 0x2c : reserved
-- 0x30 : Data signal of code_step
--        bit 31~0 - code_step[31:0] (Read/Write)
-- 0x34 : reserved
-- (SC = Self Clear, COR = Clear on Read, TOW = Toggle on Write, COH = Clear on Handshake)

architecture behave of gps_tracker_config_s_axi is
    type states is (wridle, wrdata, wrresp, wrreset, rdidle, rddata, rdreset);  -- read and write fsm states
    signal wstate  : states := wrreset;
    signal rstate  : states := rdreset;
    signal wnext, rnext: states;
    constant ADDR_AP_CTRL                   : INTEGER := 16#00#;
    constant ADDR_GIE                       : INTEGER := 16#04#;
    constant ADDR_IER                       : INTEGER := 16#08#;
    constant ADDR_ISR                       : INTEGER := 16#0c#;
    constant ADDR_PRN_DATA_0                : INTEGER := 16#10#;
    constant ADDR_PRN_CTRL                  : INTEGER := 16#14#;
    constant ADDR_CARRIER_STEP_DATA_0       : INTEGER := 16#18#;
    constant ADDR_CARRIER_STEP_CTRL         : INTEGER := 16#1c#;
    constant ADDR_CARRIER_PHASE_INIT_DATA_0 : INTEGER := 16#20#;
    constant ADDR_CARRIER_PHASE_INIT_CTRL   : INTEGER := 16#24#;
    constant ADDR_CODE_PHASE_INIT_DATA_0    : INTEGER := 16#28#;
    constant ADDR_CODE_PHASE_INIT_CTRL      : INTEGER := 16#2c#;
    constant ADDR_CODE_STEP_DATA_0          : INTEGER := 16#30#;
    constant ADDR_CODE_STEP_CTRL            : INTEGER := 16#34#;
    constant ADDR_IE_ACC_DATA_0             : INTEGER := 16#40#;
    constant ADDR_QE_ACC_DATA_0             : INTEGER := 16#48#;
    constant ADDR_IP_ACC_DATA_0             : INTEGER := 16#50#;
    constant ADDR_QP_ACC_DATA_0             : INTEGER := 16#58#;
    constant ADDR_IL_ACC_DATA_0             : INTEGER := 16#60#;
    constant ADDR_QL_ACC_DATA_0             : INTEGER := 16#68#;
    constant ADDR_FINAL_CARRIER_PHASE_DATA_0: INTEGER := 16#70#;
    constant ADDR_FINAL_CODE_PHASE_DATA_0   : INTEGER := 16#78#;
    -- MILESTONE 3 interrupt observability. Like AP_CTRL/GIE/IER/ISR these are
    -- GLOBAL, not per-channel banked: one FSM drives all four channels together,
    -- so there is one epoch stream and one DMA burst to report on.
    --
    -- 0x80 IRQ_STATUS  (read / write-1-to-clear)
    --        bit 0  EPOCH_PENDING -- set by epoch_pulse, W1C
    --        bit 1  STREAM_DONE   -- set by stream_done_pulse, W1C
    --        bit 2  (write only)  -- write 1 to reset EPOCH_COUNT to zero
    -- 0x84 EPOCH_COUNT (read only, 16 bit, wraps at 65535)
    --
    -- These exist so interrupt behaviour can be verified by POLLING, with no
    -- interrupt handler and no UIO driver. Under PYNQ Linux the PS reads 0x84 and
    -- confirms it equals the number of epochs run; bare-metal additionally proves
    -- delivery through IRQ_F2P via XScuGic. Each stack verifies the half that is
    -- cheap on it, and an RTL error cannot hide until the bare-metal stage.
    constant ADDR_IRQ_STATUS                : INTEGER := 16#80#;
    constant ADDR_EPOCH_COUNT               : INTEGER := 16#84#;
    -- FOUR-CHANNEL BUILD: ADDR_BITS widened 9->10. Bits 9:8 (2 bits) are the channel
    -- select: 0x000-0x0FF=ch0, 0x100-0x1FF=ch1, 0x200-0x2FF=ch2, 0x300-0x3FF=ch3, each at
    -- the same per-register offsets as the single-channel design. AP_CTRL/GIE/IER/ISR
    -- (0x00-0x0C) are NOT banked -- one shared start/done FSM drives all 4 channels
    -- together (still a broadcast proving step, see gps_tracker.vhd).
    constant ADDR_BITS                      : INTEGER := 10;

    signal waddr               : UNSIGNED(ADDR_BITS-1 downto 0);
    signal wmask               : UNSIGNED(C_S_AXI_DATA_WIDTH-1 downto 0);
    signal aw_hs               : STD_LOGIC;
    signal w_hs                : STD_LOGIC;
    signal rdata_data          : UNSIGNED(C_S_AXI_DATA_WIDTH-1 downto 0);
    signal ar_hs               : STD_LOGIC;
    signal raddr               : UNSIGNED(ADDR_BITS-1 downto 0);
    signal AWREADY_t           : STD_LOGIC;
    signal WREADY_t            : STD_LOGIC;
    signal ARREADY_t           : STD_LOGIC;
    signal RVALID_t            : STD_LOGIC;
    -- internal registers
    signal int_ap_idle         : STD_LOGIC := '0';
    signal int_ap_ready        : STD_LOGIC := '0';
    signal task_ap_ready       : STD_LOGIC;
    signal int_ap_done         : STD_LOGIC := '0';
    signal task_ap_done        : STD_LOGIC;
    signal int_task_ap_done    : STD_LOGIC := '0';
    signal int_ap_start        : STD_LOGIC := '0';
    signal int_interrupt       : STD_LOGIC := '0';
    signal int_auto_restart    : STD_LOGIC := '0';
    signal auto_restart_status : STD_LOGIC := '0';
    signal auto_restart_done   : STD_LOGIC;
    signal int_gie             : STD_LOGIC := '0';
    signal int_ier             : UNSIGNED(1 downto 0) := (others => '0');
    signal int_isr             : UNSIGNED(1 downto 0) := (others => '0');
    -- MILESTONE 3: sticky interrupt flags and epoch counter (see ADDR_IRQ_STATUS).
    signal int_irq_sticky      : UNSIGNED(1 downto 0)  := (others => '0');
    signal int_epoch_count     : UNSIGNED(15 downto 0) := (others => '0');
    signal int_prn             : UNSIGNED(31 downto 0) := (others => '0');
    signal int_carrier_step    : UNSIGNED(127 downto 0) := (others => '0');
    signal int_carrier_phase_init : UNSIGNED(127 downto 0) := (others => '0');
    signal int_code_phase_init : UNSIGNED(127 downto 0) := (others => '0');
    signal int_code_step       : UNSIGNED(127 downto 0) := (others => '0');

    -- FOUR-CHANNEL BUILD: channel-select bits, latched from the AXI address (now 2 bits).
    signal wchan                : UNSIGNED(1 downto 0);  -- waddr(9 downto 8): 0/1/2/3 (write side)
    signal rchan                : UNSIGNED(1 downto 0);  -- raddr(9 downto 8): 0/1/2/3 (read side)

begin
-- ----------------------- Instantiation------------------


-- ----------------------- AXI WRITE ---------------------
    AWREADY_t <=  '1' when wstate = wridle else '0';
    AWREADY   <=  AWREADY_t;
    WREADY_t  <=  '1' when wstate = wrdata else '0';
    WREADY    <=  WREADY_t;
    BRESP     <=  "00";  -- OKAY
    BVALID    <=  '1' when wstate = wrresp else '0';
    wmask     <=  (31 downto 24 => WSTRB(3), 23 downto 16 => WSTRB(2), 15 downto 8 => WSTRB(1), 7 downto 0 => WSTRB(0));
    aw_hs     <=  AWVALID and AWREADY_t;
    w_hs      <=  WVALID and WREADY_t;

    -- write FSM
    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                wstate <= wrreset;
            elsif (ACLK_EN = '1') then
                wstate <= wnext;
            end if;
        end if;
    end process;

    process (wstate, AWVALID, WVALID, BREADY)
    begin
        case (wstate) is
        when wridle =>
            if (AWVALID = '1') then
                wnext <= wrdata;
            else
                wnext <= wridle;
            end if;
        when wrdata =>
            if (WVALID = '1') then
                wnext <= wrresp;
            else
                wnext <= wrdata;
            end if;
        when wrresp =>
            if (BREADY = '1') then
                wnext <= wridle;
            else
                wnext <= wrresp;
            end if;
        when others =>
            wnext <= wridle;
        end case;
    end process;

    waddr_proc : process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ACLK_EN = '1') then
                if (aw_hs = '1') then
                    waddr <= UNSIGNED(AWADDR(ADDR_BITS-1 downto 0));
                end if;
            end if;
        end if;
    end process;
    wchan <= waddr(9 downto 8);  -- FOUR-CHANNEL BUILD: bits 9:8 select the channel for banked registers

-- ----------------------- AXI READ ----------------------
    ARREADY_t <= '1' when (rstate = rdidle) else '0';
    ARREADY <= ARREADY_t;
    RDATA   <= STD_LOGIC_VECTOR(rdata_data);
    RRESP   <= "00";  -- OKAY
    RVALID_t  <= '1' when (rstate = rddata) else '0';
    RVALID    <= RVALID_t;
    ar_hs   <= ARVALID and ARREADY_t;
    raddr   <= UNSIGNED(ARADDR(ADDR_BITS-1 downto 0));
    rchan   <= raddr(9 downto 8);  -- FOUR-CHANNEL BUILD: bits 9:8 select the channel for banked registers

    -- read FSM
    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                rstate <= rdreset;
            elsif (ACLK_EN = '1') then
                rstate <= rnext;
            end if;
        end if;
    end process;

    process (rstate, ARVALID, RREADY, RVALID_t)
    begin
        case (rstate) is
        when rdidle =>
            if (ARVALID = '1') then
                rnext <= rddata;
            else
                rnext <= rdidle;
            end if;
        when rddata =>
            if (RREADY = '1' and RVALID_t = '1') then
                rnext <= rdidle;
            else
                rnext <= rddata;
            end if;
        when others =>
            rnext <= rdidle;
        end case;
    end process;

    rdata_proc : process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ACLK_EN = '1') then
                if (ar_hs = '1') then
                    rdata_data <= (others => '0');
                    -- TWO-CHANNEL PROVING STEP: case selector masks off the channel bit (bit 8)
                    -- so the same offsets serve both banks; rchan then picks ch0 (low half) vs
                    -- ch1 (high half) of each doubled-width status input.
                    case (TO_INTEGER(raddr(7 downto 0))) is
                    when ADDR_AP_CTRL =>
                        rdata_data(9) <= int_interrupt;
                        rdata_data(7) <= int_auto_restart;
                        rdata_data(3) <= int_ap_ready;
                        rdata_data(2) <= int_ap_idle;
                        rdata_data(1) <= int_task_ap_done;
                        rdata_data(0) <= int_ap_start;
                    when ADDR_GIE =>
                        rdata_data(0) <= int_gie;
                    when ADDR_IER =>
                        rdata_data(1 downto 0) <= int_ier;
                    when ADDR_ISR =>
                        rdata_data(1 downto 0) <= int_isr;
                    -- MILESTONE 3. Global (unbanked), same as AP_CTRL/GIE/IER/ISR.
                    when ADDR_IRQ_STATUS =>
                        rdata_data(1 downto 0) <= int_irq_sticky;
                    when ADDR_EPOCH_COUNT =>
                        rdata_data <= RESIZE(int_epoch_count, 32);
                    when ADDR_PRN_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= RESIZE(int_prn(7 downto 0), 32);
                        when 1 =>
                            rdata_data <= RESIZE(int_prn(15 downto 8), 32);
                        when 2 =>
                            rdata_data <= RESIZE(int_prn(23 downto 16), 32);
                        when others =>
                            rdata_data <= RESIZE(int_prn(31 downto 24), 32);
                        end case;
                    when ADDR_CARRIER_STEP_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= int_carrier_step(31 downto 0);
                        when 1 =>
                            rdata_data <= int_carrier_step(63 downto 32);
                        when 2 =>
                            rdata_data <= int_carrier_step(95 downto 64);
                        when others =>
                            rdata_data <= int_carrier_step(127 downto 96);
                        end case;
                    when ADDR_CARRIER_PHASE_INIT_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= int_carrier_phase_init(31 downto 0);
                        when 1 =>
                            rdata_data <= int_carrier_phase_init(63 downto 32);
                        when 2 =>
                            rdata_data <= int_carrier_phase_init(95 downto 64);
                        when others =>
                            rdata_data <= int_carrier_phase_init(127 downto 96);
                        end case;
                    when ADDR_CODE_PHASE_INIT_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= int_code_phase_init(31 downto 0);
                        when 1 =>
                            rdata_data <= int_code_phase_init(63 downto 32);
                        when 2 =>
                            rdata_data <= int_code_phase_init(95 downto 64);
                        when others =>
                            rdata_data <= int_code_phase_init(127 downto 96);
                        end case;
                    when ADDR_CODE_STEP_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= int_code_step(31 downto 0);
                        when 1 =>
                            rdata_data <= int_code_step(63 downto 32);
                        when 2 =>
                            rdata_data <= int_code_step(95 downto 64);
                        when others =>
                            rdata_data <= int_code_step(127 downto 96);
                        end case;
                    when ADDR_IE_ACC_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= UNSIGNED(Ie_acc(31 downto 0));
                        when 1 =>
                            rdata_data <= UNSIGNED(Ie_acc(63 downto 32));
                        when 2 =>
                            rdata_data <= UNSIGNED(Ie_acc(95 downto 64));
                        when others =>
                            rdata_data <= UNSIGNED(Ie_acc(127 downto 96));
                        end case;
                    when ADDR_QE_ACC_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= UNSIGNED(Qe_acc(31 downto 0));
                        when 1 =>
                            rdata_data <= UNSIGNED(Qe_acc(63 downto 32));
                        when 2 =>
                            rdata_data <= UNSIGNED(Qe_acc(95 downto 64));
                        when others =>
                            rdata_data <= UNSIGNED(Qe_acc(127 downto 96));
                        end case;
                    when ADDR_IP_ACC_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= UNSIGNED(Ip_acc(31 downto 0));
                        when 1 =>
                            rdata_data <= UNSIGNED(Ip_acc(63 downto 32));
                        when 2 =>
                            rdata_data <= UNSIGNED(Ip_acc(95 downto 64));
                        when others =>
                            rdata_data <= UNSIGNED(Ip_acc(127 downto 96));
                        end case;
                    when ADDR_QP_ACC_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= UNSIGNED(Qp_acc(31 downto 0));
                        when 1 =>
                            rdata_data <= UNSIGNED(Qp_acc(63 downto 32));
                        when 2 =>
                            rdata_data <= UNSIGNED(Qp_acc(95 downto 64));
                        when others =>
                            rdata_data <= UNSIGNED(Qp_acc(127 downto 96));
                        end case;
                    when ADDR_IL_ACC_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= UNSIGNED(Il_acc(31 downto 0));
                        when 1 =>
                            rdata_data <= UNSIGNED(Il_acc(63 downto 32));
                        when 2 =>
                            rdata_data <= UNSIGNED(Il_acc(95 downto 64));
                        when others =>
                            rdata_data <= UNSIGNED(Il_acc(127 downto 96));
                        end case;
                    when ADDR_QL_ACC_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= UNSIGNED(Ql_acc(31 downto 0));
                        when 1 =>
                            rdata_data <= UNSIGNED(Ql_acc(63 downto 32));
                        when 2 =>
                            rdata_data <= UNSIGNED(Ql_acc(95 downto 64));
                        when others =>
                            rdata_data <= UNSIGNED(Ql_acc(127 downto 96));
                        end case;
                    when ADDR_FINAL_CARRIER_PHASE_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= UNSIGNED(final_carrier_phase(31 downto 0));
                        when 1 =>
                            rdata_data <= UNSIGNED(final_carrier_phase(63 downto 32));
                        when 2 =>
                            rdata_data <= UNSIGNED(final_carrier_phase(95 downto 64));
                        when others =>
                            rdata_data <= UNSIGNED(final_carrier_phase(127 downto 96));
                        end case;
                    when ADDR_FINAL_CODE_PHASE_DATA_0 =>
                        case TO_INTEGER(rchan) is
                        when 0 =>
                            rdata_data <= UNSIGNED(final_code_phase(31 downto 0));
                        when 1 =>
                            rdata_data <= UNSIGNED(final_code_phase(63 downto 32));
                        when 2 =>
                            rdata_data <= UNSIGNED(final_code_phase(95 downto 64));
                        when others =>
                            rdata_data <= UNSIGNED(final_code_phase(127 downto 96));
                        end case;
                    when others =>
                        NULL;
                    end case;
                end if;
            end if;
        end if;
    end process;

-- ----------------------- Register logic ----------------
    interrupt            <= int_interrupt;
    ap_start             <= int_ap_start;
    task_ap_done         <= (ap_done and not auto_restart_status) or auto_restart_done;
    task_ap_ready        <= ap_ready and not int_auto_restart;
    auto_restart_done    <= auto_restart_status and (ap_idle and not int_ap_idle);
    prn                  <= STD_LOGIC_VECTOR(int_prn);
    carrier_step         <= STD_LOGIC_VECTOR(int_carrier_step);
    carrier_phase_init   <= STD_LOGIC_VECTOR(int_carrier_phase_init);
    code_phase_init      <= STD_LOGIC_VECTOR(int_code_phase_init);
    code_step            <= STD_LOGIC_VECTOR(int_code_step);

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_interrupt <= '0';
            elsif (ACLK_EN = '1') then
                if (int_gie = '1' and (int_isr(0) or int_isr(1)) = '1') then
                    int_interrupt <= '1';
                else
                    int_interrupt <= '0';
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_ap_start <= '0';
            elsif (ACLK_EN = '1') then
                if (w_hs = '1' and waddr = ADDR_AP_CTRL and WSTRB(0) = '1' and WDATA(0) = '1') then
                    int_ap_start <= '1';
                elsif (ap_ready = '1') then
                    int_ap_start <= int_auto_restart; -- clear on handshake/auto restart
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_ap_done <= '0';
            elsif (ACLK_EN = '1') then
                if (true) then
                    int_ap_done <= ap_done;
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_task_ap_done <= '0';
            elsif (ACLK_EN = '1') then
                if (task_ap_done = '1') then
                    int_task_ap_done <= '1';
                elsif (ar_hs = '1' and raddr = ADDR_AP_CTRL) then
                    int_task_ap_done <= '0'; -- clear on read
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_ap_idle <= '0';
            elsif (ACLK_EN = '1') then
                if (true) then
                    int_ap_idle <= ap_idle;
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_ap_ready <= '0';
            elsif (ACLK_EN = '1') then
                if (task_ap_ready = '1') then
                    int_ap_ready <= '1';
                elsif (ar_hs = '1' and raddr = ADDR_AP_CTRL) then
                    int_ap_ready <= '0';
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_auto_restart <= '0';
            elsif (ACLK_EN = '1') then
                if (w_hs = '1' and waddr = ADDR_AP_CTRL and WSTRB(0) = '1') then
                    int_auto_restart <= WDATA(7);
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                auto_restart_status <= '0';
            elsif (ACLK_EN = '1') then
                if (int_auto_restart = '1') then
                    auto_restart_status <= '1';
                elsif (ap_idle = '1') then
                    auto_restart_status <= '0';
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_gie <= '0';
            elsif (ACLK_EN = '1') then
                if (w_hs = '1' and waddr = ADDR_GIE and WSTRB(0) = '1') then
                    int_gie <= WDATA(0);
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_ier <= (others=>'0');
            elsif (ACLK_EN = '1') then
                if (w_hs = '1' and waddr = ADDR_IER and WSTRB(0) = '1') then
                    int_ier <= UNSIGNED(WDATA(1 downto 0));
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_isr(0) <= '0';
            elsif (ACLK_EN = '1') then
                if (int_ier(0) = '1' and ap_done = '1') then
                    int_isr(0) <= '1';
                elsif (w_hs = '1' and waddr = ADDR_ISR and WSTRB(0) = '1') then
                    int_isr(0) <= int_isr(0) xor WDATA(0); -- toggle on write
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_isr(1) <= '0';
            elsif (ACLK_EN = '1') then
                if (int_ier(1) = '1' and ap_ready = '1') then
                    int_isr(1) <= '1';
                elsif (w_hs = '1' and waddr = ADDR_ISR and WSTRB(0) = '1') then
                    int_isr(1) <= int_isr(1) xor WDATA(1); -- toggle on write
                end if;
            end if;
        end if;
    end process;

    --------------------------------------------------------------------------------
    -- MILESTONE 3: sticky interrupt flags at ADDR_IRQ_STATUS (0x80).
    --
    -- Write-1-to-clear, NOT the toggle-on-write used by the HLS ISR above. W1C is
    -- chosen deliberately: a toggle turns a dropped or duplicated write into a
    -- silently inverted flag, whereas a repeated W1C is idempotent. Software that
    -- clears twice still ends up in the correct state.
    --
    -- Set beats clear. If an event pulse arrives on the same cycle the PS is
    -- clearing the flag, the flag stays set -- losing an interrupt is worse than
    -- reporting one the software thought it had already acknowledged.
    --------------------------------------------------------------------------------
    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_irq_sticky <= (others => '0');
            elsif (ACLK_EN = '1') then
                -- bit 0: EPOCH_PENDING
                if (epoch_pulse = '1') then
                    int_irq_sticky(0) <= '1';
                elsif (w_hs = '1' and waddr = ADDR_IRQ_STATUS and WSTRB(0) = '1'
                       and WDATA(0) = '1') then
                    int_irq_sticky(0) <= '0';
                end if;
                -- bit 1: STREAM_DONE
                if (stream_done_pulse = '1') then
                    int_irq_sticky(1) <= '1';
                elsif (w_hs = '1' and waddr = ADDR_IRQ_STATUS and WSTRB(0) = '1'
                       and WDATA(1) = '1') then
                    int_irq_sticky(1) <= '0';
                end if;
            end if;
        end if;
    end process;

    --------------------------------------------------------------------------------
    -- MILESTONE 3: 16-bit epoch counter at ADDR_EPOCH_COUNT (0x84), read-only.
    --
    -- Reset to zero by writing 1 to bit 2 of ADDR_IRQ_STATUS. Wraps at 65535, which
    -- is well clear of the 499 epochs per run this design does.
    --
    -- Clear beats increment here -- the opposite priority to the sticky flags above,
    -- and intentionally so. Software resets this counter once before a run starts,
    -- never during one, so an explicit reset must land exactly rather than race an
    -- epoch. Do not "make this consistent" with the flags; the two have different
    -- jobs.
    --------------------------------------------------------------------------------
    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ARESET = '1') then
                int_epoch_count <= (others => '0');
            elsif (ACLK_EN = '1') then
                if (w_hs = '1' and waddr = ADDR_IRQ_STATUS and WSTRB(0) = '1'
                    and WDATA(2) = '1') then
                    int_epoch_count <= (others => '0');
                elsif (epoch_pulse = '1') then
                    int_epoch_count <= int_epoch_count + 1;
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ACLK_EN = '1') then
                if (w_hs = '1' and waddr(7 downto 0) = ADDR_PRN_DATA_0) then
                    case TO_INTEGER(wchan) is
                    when 0 =>
                        int_prn(7 downto 0) <= (UNSIGNED(WDATA(7 downto 0)) and wmask(7 downto 0)) or ((not wmask(7 downto 0)) and int_prn(7 downto 0));
                    when 1 =>
                        int_prn(15 downto 8) <= (UNSIGNED(WDATA(7 downto 0)) and wmask(7 downto 0)) or ((not wmask(7 downto 0)) and int_prn(15 downto 8));
                    when 2 =>
                        int_prn(23 downto 16) <= (UNSIGNED(WDATA(7 downto 0)) and wmask(7 downto 0)) or ((not wmask(7 downto 0)) and int_prn(23 downto 16));
                    when others =>
                        int_prn(31 downto 24) <= (UNSIGNED(WDATA(7 downto 0)) and wmask(7 downto 0)) or ((not wmask(7 downto 0)) and int_prn(31 downto 24));
                    end case;
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ACLK_EN = '1') then
                if (w_hs = '1' and waddr(7 downto 0) = ADDR_CARRIER_STEP_DATA_0) then
                    case TO_INTEGER(wchan) is
                    when 0 =>
                        int_carrier_step(31 downto 0) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_carrier_step(31 downto 0));
                    when 1 =>
                        int_carrier_step(63 downto 32) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_carrier_step(63 downto 32));
                    when 2 =>
                        int_carrier_step(95 downto 64) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_carrier_step(95 downto 64));
                    when others =>
                        int_carrier_step(127 downto 96) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_carrier_step(127 downto 96));
                    end case;
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ACLK_EN = '1') then
                if (w_hs = '1' and waddr(7 downto 0) = ADDR_CARRIER_PHASE_INIT_DATA_0) then
                    case TO_INTEGER(wchan) is
                    when 0 =>
                        int_carrier_phase_init(31 downto 0) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_carrier_phase_init(31 downto 0));
                    when 1 =>
                        int_carrier_phase_init(63 downto 32) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_carrier_phase_init(63 downto 32));
                    when 2 =>
                        int_carrier_phase_init(95 downto 64) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_carrier_phase_init(95 downto 64));
                    when others =>
                        int_carrier_phase_init(127 downto 96) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_carrier_phase_init(127 downto 96));
                    end case;
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ACLK_EN = '1') then
                if (w_hs = '1' and waddr(7 downto 0) = ADDR_CODE_PHASE_INIT_DATA_0) then
                    case TO_INTEGER(wchan) is
                    when 0 =>
                        int_code_phase_init(31 downto 0) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_code_phase_init(31 downto 0));
                    when 1 =>
                        int_code_phase_init(63 downto 32) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_code_phase_init(63 downto 32));
                    when 2 =>
                        int_code_phase_init(95 downto 64) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_code_phase_init(95 downto 64));
                    when others =>
                        int_code_phase_init(127 downto 96) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_code_phase_init(127 downto 96));
                    end case;
                end if;
            end if;
        end if;
    end process;

    process (ACLK)
    begin
        if (ACLK'event and ACLK = '1') then
            if (ACLK_EN = '1') then
                if (w_hs = '1' and waddr(7 downto 0) = ADDR_CODE_STEP_DATA_0) then
                    case TO_INTEGER(wchan) is
                    when 0 =>
                        int_code_step(31 downto 0) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_code_step(31 downto 0));
                    when 1 =>
                        int_code_step(63 downto 32) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_code_step(63 downto 32));
                    when 2 =>
                        int_code_step(95 downto 64) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_code_step(95 downto 64));
                    when others =>
                        int_code_step(127 downto 96) <= (UNSIGNED(WDATA(31 downto 0)) and wmask(31 downto 0)) or ((not wmask(31 downto 0)) and int_code_step(127 downto 96));
                    end case;
                end if;
            end if;
        end if;
    end process;


-- ----------------------- Memory logic ------------------

end architecture behave;
