defmodule Tau.Adapters.GitHubApp.CheckRunsTest do
  use ExUnit.Case, async: true

  alias Tau.Adapters.GitHubApp.CheckRuns

  @repo "acme/private-app"
  @sha String.duplicate("b", 40)
  @name "tau / ci"
  @external_id "#{@repo}:#{@sha}:#{@name}:gen:1"
  @app 90_001

  test "creates a completed check for the exact verdict under the selected App" do
    check = intent("infra_error")

    transport = fn :post, url, headers, body ->
      assert url == "https://api.github.com/repos/#{@repo}/check-runs"
      assert {"authorization", "Bearer scoped-token"} in headers

      assert %{
               "name" => @name,
               "head_sha" => @sha,
               "external_id" => @external_id,
               "status" => "completed",
               "conclusion" => "failure",
               "output" => %{"summary" => "Forge did not complete the build"}
             } = JSON.decode!(body)

      {:ok, 201, [], JSON.encode!(run(81_000))}
    end

    assert {:ok, 81_000} = port(transport).create.(check)
  end

  test "recovers the exact completed run on a later page and skips a foreign App" do
    transport = fn :get, url, _, nil ->
      parsed = URI.parse(url)
      query = URI.decode_query(parsed.query)
      assert query["per_page"] == "100"

      case {parsed.path, query["page"]} do
        {"/repos/#{@repo}/commits/#{@sha}/check-suites", "1"} ->
          assert query["app_id"] == to_string(@app)
          page("check_suites", [suite(50)], true)

        {"/repos/#{@repo}/commits/#{@sha}/check-suites", "2"} ->
          page("check_suites", [suite(60)], false)

        {"/repos/#{@repo}/check-suites/50/check-runs", "1"} ->
          assert query["filter"] == "all"
          assert query["check_name"] == @name
          foreign = Map.put(run(1), "app", %{"id" => @app + 1})
          page("check_runs", [foreign], false)

        {"/repos/#{@repo}/check-suites/60/check-runs", "1"} ->
          page("check_runs", [], true)

        {"/repos/#{@repo}/check-suites/60/check-runs", "2"} ->
          page("check_runs", [run(81_000)], false)
      end
    end

    assert {:ok, 81_000} = port(transport).find.(intent("failure"))
  end

  test "refuses duplicate or contradictory runs for one publication intent" do
    for {runs, expected} <- [
          {[run(81_000), run(81_001)], :multiple_matching_check_runs},
          {[Map.put(run(81_000), "conclusion", "success")], :check_run_verdict_mismatch}
        ] do
      transport = fn :get, url, _, nil ->
        if String.contains?(url, "/commits/") do
          page("check_suites", [suite(50)], false)
        else
          page("check_runs", runs, false)
        end
      end

      assert {:error, ^expected} = port(transport).find.(intent("failure"))
    end
  end

  defp page(key, rows, next?) do
    headers =
      if next?, do: [{"link", ~s(<https://api.github.com/example?page=2>; rel="next")}], else: []

    {:ok, 200, headers, JSON.encode!(%{key => rows, "total_count" => length(rows)})}
  end

  defp suite(id), do: %{"id" => id, "head_sha" => @sha, "app" => %{"id" => @app}}

  test "does not request checks for a repository outside the bound port" do
    transport = fn _, _, _, _ -> flunk("unexpected GitHub request") end
    other = %{intent("failure") | repo_id: "another/repo"}
    assert {:error, :check_run_repo_mismatch} = port(transport).find.(other)
    assert {:error, :check_run_repo_mismatch} = port(transport).create.(other)
  end

  defp port(transport) do
    CheckRuns.port(@repo, @app, fn -> {:ok, %{token: "scoped-token"}} end, transport)
  end

  defp intent(verdict) do
    %{
      repo_id: @repo,
      commit_sha: @sha,
      check_name: @name,
      external_id: @external_id,
      verdict: verdict,
      summary: "Forge did not complete the build"
    }
  end

  defp run(id) do
    %{
      "id" => id,
      "head_sha" => @sha,
      "name" => @name,
      "external_id" => @external_id,
      "app" => %{"id" => @app},
      "status" => "completed",
      "conclusion" => "failure"
    }
  end
end
