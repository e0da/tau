defmodule Tau.Adapters.Journal.AuthorityPolicyTest do
  use ExUnit.Case, async: true

  alias Tau.Adapters.Journal.AuthorityPolicy

  defp tmp_dir! do
    dir =
      Path.join(
        System.tmp_dir!(),
        "tau_authority_policy_test_#{System.unique_integer([:positive, :monotonic])}"
      )

    File.mkdir_p!(dir)
    on_exit(fn -> File.rm_rf!(dir) end)
    dir
  end

  defp write_policy!(dir, name, content, mode \\ 0o600) do
    path = Path.join(dir, name)
    File.write!(path, content)
    File.chmod!(path, mode)
    path
  end

  test "load/1 parses a valid policy JSON with all allowed kinds, capabilities, and optional visibility" do
    dir = tmp_dir!()

    json =
      JSON.encode!(%{
        "principals" => %{
          "principal.human_sovereign" => %{
            "kind" => "human_sovereign",
            "trust_boundary" => "boundary.primary",
            "capabilities" => [
              "open_pr",
              "push_branch",
              "approve_pr",
              "post_pr_review",
              "post_review_check",
              "arm_auto_merge",
              "cut_release_tag",
              "bypass_protect_main",
              "read_repo"
            ]
          },
          "principal.integrator_app" => %{
            "kind" => "github_app",
            "trust_boundary" => "boundary.primary",
            "capabilities" => ["push_branch", "read_repo"]
          }
        },
        "repos" => %{
          "example/public-repo" => %{
            "trust_boundary" => "boundary.primary",
            "visibility" => "public"
          },
          "example/private-repo" => %{
            "trust_boundary" => "boundary.primary",
            "visibility" => "private"
          },
          "example/minimal-repo" => %{
            "trust_boundary" => "boundary.primary"
          }
        }
      })

    path = write_policy!(dir, "policy.json", json, 0o640)

    assert {:ok,
            %{
              principals: %{
                "principal.human_sovereign" => %{
                  kind: :human_sovereign,
                  trust_boundary: "boundary.primary",
                  capabilities: [
                    :open_pr,
                    :push_branch,
                    :approve_pr,
                    :post_pr_review,
                    :post_review_check,
                    :arm_auto_merge,
                    :cut_release_tag,
                    :bypass_protect_main,
                    :read_repo
                  ]
                },
                "principal.integrator_app" => %{
                  kind: :github_app,
                  trust_boundary: "boundary.primary",
                  capabilities: [:push_branch, :read_repo]
                }
              },
              repos: %{
                "example/public-repo" => %{
                  trust_boundary: "boundary.primary",
                  visibility: "public"
                },
                "example/private-repo" => %{
                  trust_boundary: "boundary.primary",
                  visibility: "private"
                },
                "example/minimal-repo" => %{
                  trust_boundary: "boundary.primary"
                }
              }
            }} == AuthorityPolicy.load(path)
  end

  test "load/1 rejects symlinks, directories, missing files, and group/world-writable modes" do
    dir = tmp_dir!()
    valid_json = JSON.encode!(%{"principals" => %{}, "repos" => %{}})

    target = write_policy!(dir, "target.json", valid_json, 0o600)
    symlink = Path.join(dir, "link.json")
    File.ln_s!(target, symlink)

    assert {:error, :symlink_not_allowed} = AuthorityPolicy.load(symlink)
    assert {:error, :invalid_policy_file} = AuthorityPolicy.load(dir)
    assert {:error, :policy_unavailable} = AuthorityPolicy.load(Path.join(dir, "missing.json"))

    world_writable = write_policy!(dir, "world.json", valid_json, 0o666)
    assert {:error, :insecure_policy_permissions} = AuthorityPolicy.load(world_writable)

    group_writable = write_policy!(dir, "group.json", valid_json, 0o660)
    assert {:error, :insecure_policy_permissions} = AuthorityPolicy.load(group_writable)
  end

  test "load/1 rejects malformed JSON, unknown kinds/capabilities, and missing required fields" do
    dir = tmp_dir!()

    malformed = write_policy!(dir, "malformed.json", "{not json")
    assert {:error, :invalid_policy_json} = AuthorityPolicy.load(malformed)

    non_map = write_policy!(dir, "array.json", "[]")
    assert {:error, :invalid_policy_json} = AuthorityPolicy.load(non_map)

    missing_repos = write_policy!(dir, "no_repos.json", JSON.encode!(%{"principals" => %{}}))
    assert {:error, :invalid_policy_schema} = AuthorityPolicy.load(missing_repos)

    unknown_kind =
      write_policy!(
        dir,
        "unknown_kind.json",
        JSON.encode!(%{
          "principals" => %{
            "principal.bad" => %{
              "kind" => "never_create_this_atom_kind",
              "trust_boundary" => "boundary.primary",
              "capabilities" => ["read_repo"]
            }
          },
          "repos" => %{}
        })
      )

    assert {:error, :unknown_principal_kind} = AuthorityPolicy.load(unknown_kind)

    unknown_cap =
      write_policy!(
        dir,
        "unknown_cap.json",
        JSON.encode!(%{
          "principals" => %{
            "principal.bad" => %{
              "kind" => "github_app",
              "trust_boundary" => "boundary.primary",
              "capabilities" => ["never_create_this_atom_cap"]
            }
          },
          "repos" => %{}
        })
      )

    assert {:error, :unknown_capability} = AuthorityPolicy.load(unknown_cap)

    missing_field =
      write_policy!(
        dir,
        "missing_field.json",
        JSON.encode!(%{
          "principals" => %{
            "principal.bad" => %{
              "kind" => "github_app",
              "capabilities" => ["read_repo"]
            }
          },
          "repos" => %{}
        })
      )

    assert {:error, :invalid_principal} = AuthorityPolicy.load(missing_field)

    blank_visibility =
      write_policy!(
        dir,
        "blank_vis.json",
        JSON.encode!(%{
          "principals" => %{},
          "repos" => %{
            "example/repo" => %{
              "trust_boundary" => "boundary.primary",
              "visibility" => ""
            }
          }
        })
      )

    assert {:error, :invalid_repo_visibility} = AuthorityPolicy.load(blank_visibility)
  end
end
