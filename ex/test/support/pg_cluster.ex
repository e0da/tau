defmodule Tau.Test.PgCluster do
  @moduledoc """
  Starts a throwaway local PostgreSQL cluster on a Unix socket for ExUnit tests.
  """

  @spec start!() :: %{dir: String.t(), socket_dir: String.t(), conn: pid()}
  def start! do
    bin_dir = find_pg_bin_dir!()
    id = System.unique_integer([:positive, :monotonic])
    dir = Path.join(System.tmp_dir!(), "tau_pg_#{id}")
    data_dir = Path.join(dir, "data")
    socket_dir = Path.join(dir, "sock")
    File.mkdir_p!(socket_dir)

    {_, 0} =
      System.cmd(
        Path.join(bin_dir, "initdb"),
        ["-D", data_dir, "-U", "postgres", "--auth=trust", "--no-locale", "-E", "UTF8"],
        stderr_to_stdout: true
      )

    opts = "-k #{socket_dir} -h '' -c listen_addresses=''"

    {_, 0} =
      System.cmd(
        Path.join(bin_dir, "pg_ctl"),
        ["-D", data_dir, "-o", opts, "-l", Path.join(dir, "pg.log"), "start"],
        stderr_to_stdout: true
      )

    {:ok, super_conn} =
      Postgrex.start_link(socket_dir: socket_dir, username: "postgres", database: "postgres")

    Postgrex.query!(super_conn, "CREATE ROLE tau_app LOGIN NOSUPERUSER NOBYPASSRLS", [])
    Postgrex.query!(super_conn, "CREATE DATABASE tau_test OWNER tau_app", [])
    GenServer.stop(super_conn)

    {:ok, conn} =
      Postgrex.start_link(socket_dir: socket_dir, username: "tau_app", database: "tau_test")

    %{dir: dir, data_dir: data_dir, bin_dir: bin_dir, socket_dir: socket_dir, conn: conn}
  end

  @spec stop!(map()) :: :ok
  def stop!(%{dir: dir, data_dir: data_dir, bin_dir: bin_dir, conn: conn}) do
    if Process.alive?(conn), do: GenServer.stop(conn)

    System.cmd(
      Path.join(bin_dir, "pg_ctl"),
      ["-D", data_dir, "-m", "immediate", "stop"],
      stderr_to_stdout: true
    )

    File.rm_rf!(dir)
    :ok
  end

  defp find_pg_bin_dir! do
    case System.find_executable("initdb") do
      nil ->
        candidates = Path.wildcard("/usr/lib/postgresql/*/bin/initdb")

        case Enum.sort(candidates) |> List.last() do
          nil -> raise "PostgreSQL initdb not found on PATH or /usr/lib/postgresql/*/bin"
          path -> Path.dirname(path)
        end

      path ->
        Path.dirname(path)
    end
  end
end
