--------------------------------------------------------------------------------
-- com_pkg.vhd
-- Minimal VUnit-compatible `com` actor/message-passing shim for library vunit_lib.
-- Provides actor_t, net_t, msg_t, msg_type_t, new_actor, find, new_msg,
-- push/pop payload helpers (backed by queue_pkg), send, receive, has_message,
-- num_of_messages, and sync/wait_until_idle.
--------------------------------------------------------------------------------
library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

use work.queue_pkg.all;

package com_pkg is

  subtype net_t is std_logic;
  signal net : net_t := 'L';

  type actor_t is record
    id : natural;
  end record actor_t;

  constant null_actor : actor_t := (id => 0);

  type msg_type_t is record
    id : natural;
  end record msg_type_t;

  constant null_msg_type : msg_type_t := (id => 0);

  type msg_t is record
    id       : natural;
    msg_type : msg_type_t;
    sender   : actor_t;
    data     : queue_t;
  end record msg_t;

  constant null_msg : msg_t := (
    id       => 0,
    msg_type => null_msg_type,
    sender   => null_actor,
    data     => null_queue
  );

  impure function new_actor(name : string := "") return actor_t;
  impure function find(name : string) return actor_t;
  impure function new_msg_type(name : string := "") return msg_type_t;

  impure function new_msg(
    msg_type : msg_type_t := null_msg_type;
    sender   : actor_t    := null_actor
  ) return msg_t;

  procedure delete(variable msg : inout msg_t);
  function message_type(msg : msg_t) return msg_type_t;

  -- Payload push/pop on msg_t
  procedure push(msg : msg_t; value : integer);
  procedure push(msg : msg_t; value : boolean);
  procedure push(msg : msg_t; value : std_logic);
  procedure push(msg : msg_t; value : std_logic_vector);
  procedure push(msg : msg_t; value : unsigned);
  procedure push(msg : msg_t; value : signed);
  procedure push(msg : msg_t; value : string);

  impure function pop_integer(msg : msg_t) return integer;
  impure function pop_boolean(msg : msg_t) return boolean;
  impure function pop_std_ulogic(msg : msg_t) return std_logic;
  impure function pop_std_ulogic_vector(msg : msg_t) return std_logic_vector;
  impure function pop_unsigned(msg : msg_t) return unsigned;
  impure function pop_signed(msg : msg_t) return signed;
  impure function pop_string(msg : msg_t) return string;

  -- Actor mailbox operations
  procedure send(
    signal net   : inout net_t;
    receiver     : actor_t;
    variable msg : inout msg_t
  );

  procedure receive(
    signal net   : inout net_t;
    receiver     : actor_t;
    variable msg : out msg_t
  );

  impure function has_message(receiver : actor_t) return boolean;
  impure function num_of_messages(receiver : actor_t) return natural;

  procedure wait_until_idle(
    signal net : inout net_t;
    actor      : actor_t
  );

end package com_pkg;

library ieee;
use ieee.std_logic_1164.all;
use ieee.numeric_std.all;

library tbf;
use tbf.tbf_pkg.all;

use work.queue_pkg.all;

package body com_pkg is

  type t_com_state is protected
    impure function alloc_actor(name : string) return natural;
    impure function find_actor(name : string) return natural;
    impure function alloc_msg_type return natural;
    impure function alloc_msg_id return natural;
    procedure enqueue_msg(
      actor_id  : natural;
      msg_id    : natural;
      mtype_id  : natural;
      sender_id : natural;
      q_id      : natural
    );
    impure function mailbox_len(actor_id : natural) return natural;
    procedure dequeue_msg(
      actor_id  : in  natural;
      msg_id    : out natural;
      mtype_id  : out natural;
      sender_id : out natural;
      q_id      : out natural;
      ok        : out boolean
    );
  end protected t_com_state;

  type t_com_state is protected body
    type t_str_acc is access string;

    type t_mnode;
    type t_mptr is access t_mnode;
    type t_mnode is record
      msg_id    : natural;
      mtype_id  : natural;
      sender_id : natural;
      q_id      : natural;
      nxt       : t_mptr;
    end record t_mnode;

    type t_actor_slot is record
      name : t_str_acc;
      head : t_mptr;
      tail : t_mptr;
      len  : natural;
    end record t_actor_slot;

    type t_actor_arr is array (natural range <>) of t_actor_slot;
    type t_actor_arr_ptr is access t_actor_arr;

    variable v_actors   : t_actor_arr_ptr := null;
    variable v_n_actors : natural := 0;
    variable v_n_mtypes : natural := 0;
    variable v_n_msgs   : natural := 0;

    procedure p_grow is
      variable v_cap : natural;
      variable v_arr : t_actor_arr_ptr;
    begin
      if v_actors = null then
        v_cap    := 8;
        v_actors := new t_actor_arr(1 to v_cap);
        for i in 1 to v_cap loop
          v_actors(i) := (name => null, head => null, tail => null, len => 0);
        end loop;
      elsif v_n_actors >= v_actors'high then
        v_cap := v_actors'high * 2;
        v_arr := new t_actor_arr(1 to v_cap);
        for i in 1 to v_actors'high loop
          v_arr(i) := v_actors(i);
        end loop;
        for i in v_actors'high + 1 to v_cap loop
          v_arr(i) := (name => null, head => null, tail => null, len => 0);
        end loop;
        deallocate(v_actors);
        v_actors := v_arr;
      end if;
    end procedure p_grow;

    impure function alloc_actor(name : string) return natural is
    begin
      p_grow;
      v_n_actors := v_n_actors + 1;
      if name'length > 0 then
        v_actors(v_n_actors).name := new string'(name);
      else
        v_actors(v_n_actors).name := null;
      end if;
      return v_n_actors;
    end function alloc_actor;

    impure function find_actor(name : string) return natural is
    begin
      if v_actors = null then
        return 0;
      end if;
      for i in 1 to v_n_actors loop
        if v_actors(i).name /= null and v_actors(i).name.all = name then
          return i;
        end if;
      end loop;
      return 0;
    end function find_actor;

    impure function alloc_msg_type return natural is
    begin
      v_n_mtypes := v_n_mtypes + 1;
      return v_n_mtypes;
    end function alloc_msg_type;

    impure function alloc_msg_id return natural is
    begin
      v_n_msgs := v_n_msgs + 1;
      return v_n_msgs;
    end function alloc_msg_id;

    procedure enqueue_msg(
      actor_id  : natural;
      msg_id    : natural;
      mtype_id  : natural;
      sender_id : natural;
      q_id      : natural
    ) is
      variable v_n : t_mptr;
    begin
      if v_actors = null or actor_id < 1 or actor_id > v_n_actors then
        tbf_fail("com_pkg: send to invalid actor");
        return;
      end if;
      v_n := new t_mnode'(
        msg_id    => msg_id,
        mtype_id  => mtype_id,
        sender_id => sender_id,
        q_id      => q_id,
        nxt       => null
      );
      if v_actors(actor_id).tail = null then
        v_actors(actor_id).head := v_n;
        v_actors(actor_id).tail := v_n;
      else
        v_actors(actor_id).tail.nxt := v_n;
        v_actors(actor_id).tail     := v_n;
      end if;
      v_actors(actor_id).len := v_actors(actor_id).len + 1;
    end procedure enqueue_msg;

    impure function mailbox_len(actor_id : natural) return natural is
    begin
      if v_actors = null or actor_id < 1 or actor_id > v_n_actors then
        return 0;
      end if;
      return v_actors(actor_id).len;
    end function mailbox_len;

    procedure dequeue_msg(
      actor_id  : in  natural;
      msg_id    : out natural;
      mtype_id  : out natural;
      sender_id : out natural;
      q_id      : out natural;
      ok        : out boolean
    ) is
      variable v_n : t_mptr;
    begin
      if v_actors = null or actor_id < 1 or actor_id > v_n_actors
         or v_actors(actor_id).head = null then
        msg_id    := 0;
        mtype_id  := 0;
        sender_id := 0;
        q_id      := 0;
        ok        := false;
        return;
      end if;
      v_n       := v_actors(actor_id).head;
      msg_id    := v_n.msg_id;
      mtype_id  := v_n.mtype_id;
      sender_id := v_n.sender_id;
      q_id      := v_n.q_id;
      v_actors(actor_id).head := v_n.nxt;
      if v_actors(actor_id).head = null then
        v_actors(actor_id).tail := null;
      end if;
      v_actors(actor_id).len := v_actors(actor_id).len - 1;
      deallocate(v_n);
      ok := true;
    end procedure dequeue_msg;
  end protected body t_com_state;

  shared variable v_com : t_com_state;

  impure function new_actor(name : string := "") return actor_t is
  begin
    return (id => v_com.alloc_actor(name));
  end function new_actor;

  impure function find(name : string) return actor_t is
  begin
    return (id => v_com.find_actor(name));
  end function find;

  impure function new_msg_type(name : string := "") return msg_type_t is
  begin
    return (id => v_com.alloc_msg_type);
  end function new_msg_type;

  impure function new_msg(
    msg_type : msg_type_t := null_msg_type;
    sender   : actor_t    := null_actor
  ) return msg_t is
  begin
    return (
      id       => v_com.alloc_msg_id,
      msg_type => msg_type,
      sender   => sender,
      data     => new_queue
    );
  end function new_msg;

  procedure delete(variable msg : inout msg_t) is
  begin
    flush(msg.data);
    msg := null_msg;
  end procedure delete;

  function message_type(msg : msg_t) return msg_type_t is
  begin
    return msg.msg_type;
  end function message_type;

  procedure push(msg : msg_t; value : integer) is
  begin
    push(msg.data, value);
  end procedure push;

  procedure push(msg : msg_t; value : boolean) is
  begin
    push(msg.data, value);
  end procedure push;

  procedure push(msg : msg_t; value : std_logic) is
  begin
    push(msg.data, value);
  end procedure push;

  procedure push(msg : msg_t; value : std_logic_vector) is
  begin
    push(msg.data, value);
  end procedure push;

  procedure push(msg : msg_t; value : unsigned) is
  begin
    push(msg.data, value);
  end procedure push;

  procedure push(msg : msg_t; value : signed) is
  begin
    push(msg.data, value);
  end procedure push;

  procedure push(msg : msg_t; value : string) is
  begin
    push(msg.data, value);
  end procedure push;

  impure function pop_integer(msg : msg_t) return integer is
  begin
    return pop_integer(msg.data);
  end function pop_integer;

  impure function pop_boolean(msg : msg_t) return boolean is
  begin
    return pop_boolean(msg.data);
  end function pop_boolean;

  impure function pop_std_ulogic(msg : msg_t) return std_logic is
  begin
    return pop_std_ulogic(msg.data);
  end function pop_std_ulogic;

  impure function pop_std_ulogic_vector(msg : msg_t) return std_logic_vector is
  begin
    return pop_std_ulogic_vector(msg.data);
  end function pop_std_ulogic_vector;

  impure function pop_unsigned(msg : msg_t) return unsigned is
  begin
    return pop_unsigned(msg.data);
  end function pop_unsigned;

  impure function pop_signed(msg : msg_t) return signed is
  begin
    return pop_signed(msg.data);
  end function pop_signed;

  impure function pop_string(msg : msg_t) return string is
  begin
    return pop_string(msg.data);
  end function pop_string;

  procedure send(
    signal net   : inout net_t;
    receiver     : actor_t;
    variable msg : inout msg_t
  ) is
  begin
    v_com.enqueue_msg(receiver.id, msg.id, msg.msg_type.id, msg.sender.id, msg.data.id);
    msg := null_msg;
    net <= '1';
    wait for 0 ns;
    net <= 'Z';
    wait for 0 ns;
  end procedure send;

  procedure receive(
    signal net   : inout net_t;
    receiver     : actor_t;
    variable msg : out msg_t
  ) is
    variable v_mid  : natural;
    variable v_mtid : natural;
    variable v_sid  : natural;
    variable v_qid  : natural;
    variable v_ok   : boolean;
  begin
    loop
      v_com.dequeue_msg(receiver.id, v_mid, v_mtid, v_sid, v_qid, v_ok);
      if v_ok then
        msg := (
          id       => v_mid,
          msg_type => (id => v_mtid),
          sender   => (id => v_sid),
          data     => (id => v_qid)
        );
        return;
      end if;
      wait on net;
    end loop;
  end procedure receive;

  impure function has_message(receiver : actor_t) return boolean is
  begin
    return v_com.mailbox_len(receiver.id) > 0;
  end function has_message;

  impure function num_of_messages(receiver : actor_t) return natural is
  begin
    return v_com.mailbox_len(receiver.id);
  end function num_of_messages;

  procedure wait_until_idle(
    signal net : inout net_t;
    actor      : actor_t
  ) is
  begin
    while v_com.mailbox_len(actor.id) > 0 loop
      wait on net for 1 ns;
    end loop;
  end procedure wait_until_idle;

end package body com_pkg;
