defmodule Tau.Domain.PrincipalAuthorityTest do
  use ExUnit.Case, async: true

  alias Tau.Domain.PrincipalAuthority

  @policy %{
    principals: %{
      "principal.human_sovereign" => %{
        kind: :human_sovereign,
        trust_boundary: "boundary.primary",
        capabilities: [:open_pr, :push_branch, :approve_pr, :arm_auto_merge, :bypass_protect_main]
      },
      "principal.integrator_app" => %{
        kind: :github_app,
        trust_boundary: "boundary.primary",
        capabilities: [:open_pr, :push_branch, :arm_auto_merge, :read_repo]
      },
      "principal.reviewer_app" => %{
        kind: :github_app,
        trust_boundary: "boundary.primary",
        capabilities: [:post_pr_review, :post_review_check, :read_repo]
      },
      "principal.misconfigured_app" => %{
        kind: :github_app,
        trust_boundary: "boundary.primary",
        capabilities: [:approve_pr, :bypass_protect_main]
      },
      "principal.foreign_app" => %{
        kind: :github_app,
        trust_boundary: "boundary.external_org",
        capabilities: [:push_branch, :post_review_check, :read_repo]
      }
    },
    repos: %{
      "example/repo" => %{trust_boundary: "boundary.primary"},
      "external/repo" => %{trust_boundary: "boundary.external_org"}
    }
  }

  describe "authorize_write/2" do
    test "permits same-boundary principal with granted capability" do
      assert :ok ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.integrator_app",
                 repo: "example/repo",
                 capability: :push_branch
               })

      assert :ok ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.human_sovereign",
                 repo: "example/repo",
                 capability: :approve_pr
               })

      assert :ok ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.reviewer_app",
                 repo: "example/repo",
                 capability: :post_pr_review
               })
    end

    test "denies post_pr_review when capability is missing or crosses trust boundary" do
      assert {:error, :capability_denied} ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.integrator_app",
                 repo: "example/repo",
                 capability: :post_pr_review
               })

      assert {:error, :cross_boundary_write_denied} ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.reviewer_app",
                 repo: "external/repo",
                 capability: :post_pr_review
               })
    end

    test "enforces human sovereignty even if a github_app lists approve_pr or bypass_protect_main" do
      assert {:error, :human_sovereignty_violation} ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.misconfigured_app",
                 repo: "example/repo",
                 capability: :approve_pr
               })

      assert {:error, :human_sovereignty_violation} ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.misconfigured_app",
                 repo: "example/repo",
                 capability: :bypass_protect_main
               })
    end

    test "denies cross-boundary writes including reviews" do
      assert {:error, :cross_boundary_write_denied} ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.foreign_app",
                 repo: "example/repo",
                 capability: :post_review_check
               })

      assert {:error, :cross_boundary_write_denied} ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.integrator_app",
                 repo: "external/repo",
                 capability: :push_branch
               })
    end

    test "denies missing capability, unknown principal, and unknown repo" do
      assert {:error, :capability_denied} ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.reviewer_app",
                 repo: "example/repo",
                 capability: :push_branch
               })

      assert {:error, :unknown_principal} ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.ghost",
                 repo: "example/repo",
                 capability: :push_branch
               })

      assert {:error, :unknown_repo} ==
               PrincipalAuthority.authorize_write(@policy, %{
                 principal: "principal.integrator_app",
                 repo: "unknown/repo",
                 capability: :push_branch
               })

      assert {:error, :invalid_request} == PrincipalAuthority.authorize_write(%{}, %{})

      assert {:error, :invalid_request} ==
               PrincipalAuthority.authorize_write(%{principals: :bad, repos: %{}}, %{
                 principal: "p",
                 repo: "r",
                 capability: :push_branch
               })

      assert {:error, :invalid_request} ==
               PrincipalAuthority.authorize_write(
                 %{principals: %{"p" => %{kind: :github_app}}, repos: :bad},
                 %{principal: "p", repo: "r", capability: :push_branch}
               )

      malformed_policy = %{
        principals: %{
          "p.string_kind" => %{
            kind: "human_sovereign",
            trust_boundary: "boundary.primary",
            capabilities: [:approve_pr]
          },
          "p.empty_tb" => %{
            kind: :github_app,
            trust_boundary: "",
            capabilities: [:push_branch]
          }
        },
        repos: %{
          "example/repo" => %{trust_boundary: "boundary.primary"},
          "empty/repo" => %{trust_boundary: ""}
        }
      }

      assert {:error, :human_sovereignty_violation} ==
               PrincipalAuthority.authorize_write(malformed_policy, %{
                 principal: "p.string_kind",
                 repo: "example/repo",
                 capability: :approve_pr
               })

      assert {:error, :cross_boundary_write_denied} ==
               PrincipalAuthority.authorize_write(malformed_policy, %{
                 principal: "p.empty_tb",
                 repo: "empty/repo",
                 capability: :push_branch
               })

      assert {:error, :non_main_base} == PrincipalAuthority.check_auto_merge_pointer(%{})
    end
  end

  describe "check_auto_merge_pointer/1" do
    test "permits base==main when no other PR is armed" do
      assert :ok ==
               PrincipalAuthority.check_auto_merge_pointer(%{
                 base_ref: "main",
                 armed_prs: [],
                 pr_number: 42
               })

      assert :ok ==
               PrincipalAuthority.check_auto_merge_pointer(%{
                 base_ref: "main",
                 armed_prs: [42],
                 pr_number: 42
               })
    end

    test "rejects non-main base and multiple armed pointers" do
      assert {:error, :non_main_base} ==
               PrincipalAuthority.check_auto_merge_pointer(%{
                 base_ref: "feat/stack-1",
                 armed_prs: [],
                 pr_number: 43
               })

      assert {:error, :multiple_armed_pointers} ==
               PrincipalAuthority.check_auto_merge_pointer(%{
                 base_ref: "main",
                 armed_prs: [41],
                 pr_number: 42
               })
    end
  end

  describe "validate_ttl/1" do
    test "accepts positive TTL <= 3600 and rejects out-of-range values" do
      assert {:ok, 600} == PrincipalAuthority.validate_ttl(600)
      assert {:ok, 3600} == PrincipalAuthority.validate_ttl(3600)
      assert {:error, :invalid_ttl} == PrincipalAuthority.validate_ttl(0)
      assert {:error, :invalid_ttl} == PrincipalAuthority.validate_ttl(-5)
      assert {:error, :invalid_ttl} == PrincipalAuthority.validate_ttl(3601)
    end
  end
end
