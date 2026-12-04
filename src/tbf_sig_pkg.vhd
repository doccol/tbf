--------------------------------------------------------------------------------
-- tbf_sig_pkg.vhd
-- Single source for the lockstep window signature. zlib CRC-32 / IEEE 802.3
-- reflected: poly 0xEDB88320, init 0xFFFFFFFF (c_SIG_INIT), final xor
-- 0xFFFFFFFF (sig_final). One beat is ceil(width/8) bytes of the probe,
-- little endian (bits 7:0 first) and zero-padded. A window signature is
-- Python zlib.crc32(b"".join(beat_bytes)). Shared by the on-chip block
-- dbg_sig_misr and the sim monitor tbf_mon_sig. Pure functions only
-- (no textio, no now, no waits) so Quartus can synthesize them and GHDL,
-- NVC and Questa can analyse them.
-- Example: a 72-bit probe is 9 bytes per beat. Sixteen accepted beats with
-- WIN = 16 and SKIP = 0 are one window.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

package tbf_sig_pkg is
  constant c_SIG_INIT : std_logic_vector(31 downto 0) := x"FFFFFFFF";

  function sig_nbytes (width : positive) return positive;
  function sig_fold_byte (
    crc : std_logic_vector(31 downto 0);
    b   : std_logic_vector(7 downto 0)
  ) return std_logic_vector;
  function sig_fold (
    crc    : std_logic_vector(31 downto 0);
    probe  : std_logic_vector;
    nbytes : positive
  ) return std_logic_vector;
  function sig_final (crc : std_logic_vector(31 downto 0)) return std_logic_vector;
  function sig_fold_word (
    crc : std_logic_vector(31 downto 0);
    w   : std_logic_vector(31 downto 0)
  ) return std_logic_vector;
end package tbf_sig_pkg;

package body tbf_sig_pkg is

  function sig_nbytes (width : positive) return positive is
  begin
    return (width + 7) / 8;
  end function sig_nbytes;

  -- Same bit loop as crc_byte in dbg_frame_crc.vhd. Result is 32 bits.
  function sig_fold_byte (
    crc : std_logic_vector(31 downto 0);
    b   : std_logic_vector(7 downto 0)
  ) return std_logic_vector is
    variable r : std_logic_vector(31 downto 0);
  begin
    r := crc xor (x"000000" & b);
    for i in 0 to 7 loop
      if r(0) = '1' then
        r := ('0' & r(31 downto 1)) xor x"EDB88320";
      else
        r := '0' & r(31 downto 1);
      end if;
    end loop;
    return r;
  end function sig_fold_byte;

  -- Fold nbytes little-endian bytes. Bits of probe above 8*nbytes are ignored.
  function sig_fold (
    crc    : std_logic_vector(31 downto 0);
    probe  : std_logic_vector;
    nbytes : positive
  ) return std_logic_vector is
    variable p : std_logic_vector(probe'length - 1 downto 0) := probe;
    variable v : std_logic_vector(8 * nbytes - 1 downto 0) := (others => '0');
    variable c : std_logic_vector(31 downto 0);
  begin
    for i in v'range loop
      if i < p'length then
        v(i) := p(i);
      end if;
    end loop;
    c := crc;
    for i in 0 to nbytes - 1 loop
      c := sig_fold_byte(c, v(8 * i + 7 downto 8 * i));
    end loop;
    return c;
  end function sig_fold;

  function sig_final (crc : std_logic_vector(31 downto 0)) return std_logic_vector is
  begin
    return not crc;
  end function sig_final;

  -- Four little-endian bytes. TOTAL folds each completed window this way.
  function sig_fold_word (
    crc : std_logic_vector(31 downto 0);
    w   : std_logic_vector(31 downto 0)
  ) return std_logic_vector is
  begin
    return sig_fold(crc, w, 4);
  end function sig_fold_word;

end package body tbf_sig_pkg;
