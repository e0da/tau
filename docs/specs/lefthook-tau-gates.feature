Feature: Ready gate and main-push gate jobs in lefthook-tau.yml
  As the maintainer, I can pin lefthook-tau.yml in any e0da repository
  so that agents cannot bypass tau pr ready or push directly to main.

  Scenario: ready-gate refuses gh pr ready in an e0da repo
    Given a PreToolUse Bash call "gh pr ready 535" in repo "git@github.com:e0da/tau.git" on branch "feat/x"
    When the "ready" gate checks the call
    Then the gate refuses with exit 1 and stderr containing "tau pr ready"

  Scenario: ready-gate refuses gh pr create without --draft in an e0da repo
    Given a PreToolUse Bash call "gh pr create --title 'feat: x' --body 'y'" in repo "https://github.com/e0da/tau.git" on branch "feat/x"
    When the "ready" gate checks the call
    Then the gate refuses with exit 1 and stderr containing "tau pr ready"

  Scenario: ready-gate refuses gh pr ready with explicit -R e0da/tau outside an e0da repo
    Given a PreToolUse Bash call "gh pr ready 535 -R e0da/tau" in repo "https://github.com/other/repo.git" on branch "feat/x"
    When the "ready" gate checks the call
    Then the gate refuses with exit 1 and stderr containing "tau pr ready"

  Scenario: ready-gate allows gh pr create --draft in an e0da repo
    Given a PreToolUse Bash call "gh pr create --draft --title 'feat: x' --body 'y'" in repo "git@github.com:e0da/tau.git" on branch "feat/x"
    When the "ready" gate checks the call
    Then the gate allows with exit 0

  Scenario: ready-gate allows gh pr create --draft when quoted body contains shell operators
    Given a PreToolUse Bash call "gh pr create --title 'a & b' --body 'x; y | z' --draft" in repo "git@github.com:e0da/tau.git" on branch "feat/x"
    When the "ready" gate checks the call
    Then the gate allows with exit 0

  Scenario: ready-gate allows gh pr ready in a non-e0da repo
    Given a PreToolUse Bash call "gh pr ready 12" in repo "https://github.com/other/repo.git" on branch "feat/x"
    When the "ready" gate checks the call
    Then the gate allows with exit 0

  Scenario: main-push-gate refuses direct git push while on main in an e0da repo
    Given a PreToolUse Bash call "git push" in repo "git@github.com:e0da/tau.git" on branch "main"
    When the "main-push" gate checks the call
    Then the gate refuses with exit 1 and stderr containing "main"

  Scenario: main-push-gate refuses git push origin main in an e0da repo
    Given a PreToolUse Bash call "git push origin main" in repo "git@github.com:e0da/tau.git" on branch "feat/x"
    When the "main-push" gate checks the call
    Then the gate refuses with exit 1 and stderr containing "main"

  Scenario: main-push-gate refuses git push origin HEAD:main in an e0da repo
    Given a PreToolUse Bash call "git push origin HEAD:main" in repo "git@github.com:e0da/tau.git" on branch "feat/x"
    When the "main-push" gate checks the call
    Then the gate refuses with exit 1 and stderr containing "main"

  Scenario: main-push-gate refuses git push origin HEAD:refs/heads/main in an e0da repo
    Given a PreToolUse Bash call "git push -u origin +HEAD:refs/heads/main" in repo "https://github.com/e0da/tau.git" on branch "feat/x"
    When the "main-push" gate checks the call
    Then the gate refuses with exit 1 and stderr containing "main"

  Scenario: main-push-gate allows git push to a feature branch in an e0da repo
    Given a PreToolUse Bash call "git push origin feat/x" in repo "git@github.com:e0da/tau.git" on branch "feat/x"
    When the "main-push" gate checks the call
    Then the gate allows with exit 0

  Scenario: main-push-gate allows git push to main in a non-e0da repo
    Given a PreToolUse Bash call "git push origin main" in repo "https://github.com/other/repo.git" on branch "main"
    When the "main-push" gate checks the call
    Then the gate allows with exit 0

  Scenario: lefthook-tau.yml defines ready-gate and main-push-gate jobs
    Given the repository lefthook-tau.yml config
    Then it defines both "ready-gate" and "main-push-gate" under "claude-pre-tool-use"
