--------------------------------------------------------------------------------
-- tb_vunit_fifo_real.vhd
-- Realistic VUnit testbench for lib/common/rtl/byte_fifo.vhd, runnable
-- unchanged through adapters/vunit_compat/ (vunit_lib.vunit_context).
-- Uses runner_cfg_default, test_runner_setup, while test_suite / run(),
-- test_runner_cleanup, test_runner_watchdog, info(), queue_t, integer_array_t,
-- check_equal, check_relation, and check_match.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library vunit_lib;
context vunit_lib.vunit_context;

entity tb_vunit_fifo_real is
  generic (
    runner_cfg : string := runner_cfg_default
  );
end entity tb_vunit_fifo_real;

architecture sim of tb_vunit_fifo_real is
  constant c_Depth : positive := 8;
  signal clk      : std_logic := '0';
  signal rst      : std_logic := '1';
  signal wr_en    : std_logic := '0';
  signal wr_data  : std_logic_vector(7 downto 0) := (others => '0');
  signal rd_en    : std_logic := '0';
  signal rd_data  : std_logic_vector(7 downto 0);
  signal empty    : std_logic;
  signal full     : std_logic;
  signal overflow : std_logic;
  signal level    : unsigned(7 downto 0);
begin

  clk <= not clk after 5 ns;

  u_dut : entity work.byte_fifo
    generic map (g_DEPTH => c_Depth)
    port map (
      i_Clk      => clk,
      i_Rst      => rst,
      i_Wr_En    => wr_en,
      i_Wr_Data  => wr_data,
      i_Rd_En    => rd_en,
      o_Rd_Data  => rd_data,
      o_Empty    => empty,
      o_Full     => full,
      o_Overflow => overflow,
      o_Level    => level
    );

  main : process
    constant exp_q : queue_t := new_queue;
    variable vec   : integer_array_t;
    variable got   : std_logic_vector(7 downto 0);
    variable exp   : integer;

    procedure do_reset is
    begin
      rst   <= '1';
      wr_en <= '0';
      rd_en <= '0';
      wait until rising_edge(clk);
      wait until rising_edge(clk);
      rst <= '0';
      wait until rising_edge(clk);
    end procedure do_reset;
  begin
    test_runner_setup(runner, runner_cfg);

    while test_suite loop
      if run("reset_state") then
        info("checking reset state of byte_fifo");
        do_reset;
        check_equal(empty, '1', "empty after reset");
        check_equal(full, '0', "not full after reset");
        check_equal(to_integer(level), 0, "level 0 after reset");

      elsif run("push_pop_queue_and_array") then
        info("pushing and popping 6 bytes through byte_fifo");
        do_reset;
        flush(exp_q);
        vec := new_1d(length => 6, bit_width => 8, is_signed => false);
        for i in 0 to 5 loop
          set(vec, i, 16#A0# + i);
          push_byte(exp_q, get(vec, i));
          wr_en   <= '1';
          wr_data <= std_logic_vector(to_unsigned(get(vec, i), 8));
          wait until rising_edge(clk);
        end loop;
        wr_en <= '0';
        wait until rising_edge(clk);

        check_relation(to_integer(level) = 6, "level equals 6");
        check_equal(length(exp_q), 6, "model queue length");

        for i in 0 to 5 loop
          got := rd_data;
          exp := pop_byte(exp_q);
          check_equal(got, std_logic_vector(to_unsigned(exp, 8)), "fifo byte");
          check_match(got, std_logic_vector'("1010----"), "upper nibble 0xA");
          rd_en <= '1';
          wait until rising_edge(clk);
          rd_en <= '0';
          wait for 1 ns;
        end loop;

        check(is_empty(exp_q), "model queue drained");
        check_equal(empty, '1', "dut empty");
        deallocate(vec);
      end if;
    end loop;

    test_runner_cleanup(runner);
    wait;
  end process main;

  test_runner_watchdog(runner, 1 ms);
end architecture sim;
