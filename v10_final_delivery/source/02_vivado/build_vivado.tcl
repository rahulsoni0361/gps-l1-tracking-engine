# =============================================================================
# GPS L1 Tracking Engine — Multi-Board Vivado Build Script (V5)
# =============================================================================
#
# Usage:
#   vivado -mode batch -source build_vivado.tcl -tclargs <board>
#
# Supported boards:
#   pynq-z2   — TUL PYNQ-Z2        (xc7z020clg400-1)
#   zedboard  — Avnet/Digilent ZedBoard (xc7z020clg484-1)
#
# Examples:
#   vivado -mode batch -source build_vivado.tcl -tclargs pynq-z2
#   vivado -mode batch -source build_vivado.tcl -tclargs zedboard
#
# Notes:
#   - The VHDL GPS tracker IP is board-independent (pure AXI, no external pins).
#   - Only the Zynq PS configuration (DDR, MIO, Ethernet PHY) differs per board.
#   - The board preset auto-configures all PS peripherals via Vivado's board files.
#   - Output bitstream and .hwh are placed in ../deploy/<board>/
# =============================================================================

# ---- Board Selection --------------------------------------------------------
if { $argc >= 1 } {
    set board_name [lindex $argv 0]
} else {
    puts "ERROR: No board specified."
    puts "Usage: vivado -mode batch -source build_vivado.tcl -tclargs <board>"
    puts "Supported boards: pynq-z2, zedboard"
    exit 1
}

switch -exact -- $board_name {
    "pynq-z2" {
        set part_name  "xc7z020clg400-1"
        set board_part "tul.com.tw:pynq-z2:part0:1.0"
        puts "INFO: Building for PYNQ-Z2 (xc7z020clg400-1)"
    }
    "zedboard" {
        set part_name  "xc7z020clg484-1"
        set board_part "avnet-tria:zedboard:part0:1.5"
        puts "INFO: Building for ZedBoard (xc7z020clg484-1)"
    }
    default {
        puts "ERROR: Unknown board '$board_name'."
        puts "Supported boards: pynq-z2, zedboard"
        exit 1
    }
}

# ---- Path Configuration (relative to this script's location) ----------------
set script_dir   [file dirname [file normalize [info script]]]
set base_dir     [file dirname $script_dir]
set project_name "tracker_project_${board_name}"
set project_dir  "$script_dir/$project_name"
set vhdl_src_dir "$base_dir/01_vhdl"
set ip_repo_dir  "$script_dir/ip_repo"
set deploy_dir   "$base_dir/deploy/$board_name"

puts "INFO: Script dir   = $script_dir"
puts "INFO: VHDL sources = $vhdl_src_dir"
puts "INFO: Deploy dir   = $deploy_dir"

# =============================================================================
# 1. Package the VHDL as an IP Core
# =============================================================================
create_project -force ip_pkg_project $ip_repo_dir/ip_pkg_project -part $part_name
add_files $vhdl_src_dir
set_property USED_IN {simulation} [get_files $vhdl_src_dir/tb_gps_tracker.vhd]
set_property top gps_tracker [current_fileset]
update_compile_order -fileset sources_1

# Package the IP
ipx::package_project -root_dir $ip_repo_dir/gps_tracker_ip -vendor xilinx.com -library user -taxonomy /UserIP -import_files -set_current false
ipx::unload_core $ip_repo_dir/gps_tracker_ip/component.xml
ipx::edit_ip_in_project -upgrade true -name tmp_edit_project -directory $ip_repo_dir/gps_tracker_ip $ip_repo_dir/gps_tracker_ip/component.xml
ipx::current_core $ip_repo_dir/gps_tracker_ip/component.xml
set core [ipx::current_core]

# Fix Clock associations
ipx::add_bus_parameter ASSOCIATED_BUSIF [ipx::get_bus_interfaces ap_clk -of_objects $core]
set_property value "sample_in:s_axi_config" [ipx::get_bus_parameters ASSOCIATED_BUSIF -of_objects [ipx::get_bus_interfaces ap_clk -of_objects $core]]
ipx::add_bus_parameter ASSOCIATED_RESET [ipx::get_bus_interfaces ap_clk -of_objects $core]
set_property value "ap_rst_n" [ipx::get_bus_parameters ASSOCIATED_RESET -of_objects [ipx::get_bus_interfaces ap_clk -of_objects $core]]

# Remove FREQ_HZ to avoid clock frequency mismatch warnings
foreach bus_intf [ipx::get_bus_interfaces -of_objects $core] {
    if { [llength [ipx::get_bus_parameters FREQ_HZ -of_objects $bus_intf -quiet]] > 0 } {
        ipx::remove_bus_parameter FREQ_HZ $bus_intf
    }
}

# Fix memory map names
set_property name "reg_config" [ipx::get_address_blocks reg0 -of_objects [ipx::get_memory_maps s_axi_config -of_objects $core]]
set_property range 4096 [ipx::get_address_blocks reg_config -of_objects [ipx::get_memory_maps s_axi_config -of_objects $core]]

set_property core_revision 5 [ipx::current_core]
ipx::create_xgui_files [ipx::current_core]
ipx::update_checksums [ipx::current_core]
ipx::check_integrity [ipx::current_core]
ipx::save_core [ipx::current_core]
close_project

# =============================================================================
# 2. Build the Block Design
# =============================================================================
set_param board.repoPaths [list "J:/pclient/gps/v5_g484-1/vivado/xbs_temp/boards"]
create_project $project_name $project_dir -part $part_name -force
set_property board_part $board_part [current_project]

set_property ip_repo_paths $ip_repo_dir/gps_tracker_ip [current_project]
update_ip_catalog

create_bd_design "design_1"

# Instantiate Zynq PS
create_bd_cell -type ip -vlnv xilinx.com:ip:processing_system7:5.5 processing_system7_0
set_property -dict [list CONFIG.PCW_USE_S_AXI_HP0 {1}] [get_bd_cells processing_system7_0]

# Instantiate GPS Tracker IP
create_bd_cell -type ip -vlnv xilinx.com:user:gps_tracker:1.0 gps_tracker_0

# Instantiate AXI DMA (MM2S only, no scatter-gather, 20-bit length register for 64KB multi-channel feeds)
create_bd_cell -type ip -vlnv xilinx.com:ip:axi_dma:7.1 axi_dma_0
set_property -dict [list CONFIG.c_include_sg {0} CONFIG.c_include_s2mm {0} CONFIG.c_sg_length_width {20}] [get_bd_cells axi_dma_0]

# Run Connection Automation — apply_board_preset uses the board_part to configure
# DDR timings, UART MIO pins, Ethernet PHY, SD card, etc. automatically
apply_bd_automation -rule xilinx.com:bd_rule:processing_system7 -config {make_external "FIXED_IO, DDR" apply_board_preset "1" Master "Disable" Slave "Disable" }  [get_bd_cells processing_system7_0]

# Board preset resets PS7 config to board defaults, which can clear HP0 enablement
# depending on board file version. Re-assert it explicitly so DMA->PS connection works.
# Also explicitly enable Fabric Interrupts (IRQ_F2P) for PetaLinux
set_property -dict [list \
  CONFIG.PCW_USE_S_AXI_HP0 {1} \
  CONFIG.PCW_USE_FABRIC_INTERRUPT {1} \
  CONFIG.PCW_IRQ_F2P_INTR {1} \
] [get_bd_cells processing_system7_0]

if { $board_name == "zedboard" } {
    # Force UART1 for ZedBoard (board preset sometimes fails to enable it)
    set_property -dict [list \
      CONFIG.PCW_UART1_PERIPHERAL_ENABLE {1} \
      CONFIG.PCW_UART1_UART1_IO {MIO 48 .. 49} \
    ] [get_bd_cells processing_system7_0]
}

apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config { Clk_master {Auto} Clk_slave {Auto} Clk_xbar {Auto} Master {/processing_system7_0/M_AXI_GP0} Slave {/gps_tracker_0/s_axi_config} ddr_seg {Auto} intc_ip {New AXI Interconnect} master_apm {0}}  [get_bd_intf_pins gps_tracker_0/s_axi_config]
apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config { Clk_master {Auto} Clk_slave {Auto} Clk_xbar {Auto} Master {/processing_system7_0/M_AXI_GP0} Slave {/axi_dma_0/S_AXI_LITE} ddr_seg {Auto} intc_ip {/ps7_0_axi_periph} master_apm {0}}  [get_bd_intf_pins axi_dma_0/S_AXI_LITE]
apply_bd_automation -rule xilinx.com:bd_rule:axi4 -config { Clk_master {Auto} Clk_slave {Auto} Clk_xbar {Auto} Master {/axi_dma_0/M_AXI_MM2S} Slave {/processing_system7_0/S_AXI_HP0} ddr_seg {Auto} intc_ip {New AXI SmartConnect} master_apm {0}}  [get_bd_intf_pins processing_system7_0/S_AXI_HP0]

# Force explicit address mapping for s_axi_config
assign_bd_address -offset 0x40000000 -range 4096 -target_address_space /processing_system7_0/Data [get_bd_addr_segs -of_objects [get_bd_intf_pins gps_tracker_0/s_axi_config]] -force

# Connect DMA stream output to GPS tracker sample input
connect_bd_intf_net [get_bd_intf_pins axi_dma_0/M_AXIS_MM2S] [get_bd_intf_pins gps_tracker_0/sample_in]

# Instantiate Concat for Interrupts
create_bd_cell -type ip -vlnv xilinx.com:ip:xlconcat:2.1 xlconcat_0
set_property CONFIG.NUM_PORTS {2} [get_bd_cells xlconcat_0]

# Connect interrupts to Concat, and Concat to PS (irq_epoch -> In0, irq_done -> In1)
connect_bd_net [get_bd_pins gps_tracker_0/irq_epoch] [get_bd_pins xlconcat_0/In0]
connect_bd_net [get_bd_pins gps_tracker_0/irq_done] [get_bd_pins xlconcat_0/In1]
connect_bd_net [get_bd_pins xlconcat_0/dout] [get_bd_pins processing_system7_0/IRQ_F2P]

# Connect ap_clk and ap_rst_n manually if not connected by automation
if { [get_bd_nets -of_objects [get_bd_pins gps_tracker_0/ap_clk] -quiet] == "" } {
    connect_bd_net [get_bd_pins processing_system7_0/FCLK_CLK0] [get_bd_pins gps_tracker_0/ap_clk]
}
if { [get_bd_nets -of_objects [get_bd_pins gps_tracker_0/ap_rst_n] -quiet] == "" } {
    connect_bd_net [get_bd_pins rst_ps7_0_50M/peripheral_aresetn] [get_bd_pins gps_tracker_0/ap_rst_n]
}

# =============================================================================
# 3. Generate Wrapper and Bitstream
# =============================================================================
save_bd_design
validate_bd_design
make_wrapper -files [get_files $project_dir/$project_name.srcs/sources_1/bd/design_1/design_1.bd] -top
add_files -norecurse $project_dir/$project_name.gen/sources_1/bd/design_1/hdl/design_1_wrapper.v
update_compile_order -fileset sources_1

launch_runs impl_1 -to_step write_bitstream -jobs 4
wait_on_run impl_1

# =============================================================================
# 4. Export Bitstream, Hardware Handoff & Reports
# =============================================================================
file mkdir $deploy_dir
file copy -force $project_dir/$project_name.runs/impl_1/design_1_wrapper.bit $deploy_dir/tracker_hw.bit
file copy -force $project_dir/$project_name.gen/sources_1/bd/design_1/hw_handoff/design_1.hwh $deploy_dir/tracker_hw.hwh

open_run impl_1
report_timing_summary -file "$script_dir/timing_summary_${board_name}.rpt"
report_utilization -file "$script_dir/utilization_${board_name}.rpt"

# Export XSA for Vitis
write_hw_platform -fixed -include_bit -force -file $script_dir/tracker_${board_name}.xsa

set wns [get_property STATS.WNS [get_runs impl_1]]
set whs [get_property STATS.WHS [get_runs impl_1]]

puts "============================================================"
puts "SUCCESS: Bitstream & XSA for '$board_name' generated and exported."
puts "Output Bit: $deploy_dir/tracker_hw.bit"
puts "Output XSA: $script_dir/tracker_${board_name}.xsa"
puts "METRIC_WNS: $wns"
puts "METRIC_WHS: $whs"
puts "============================================================"
exit


