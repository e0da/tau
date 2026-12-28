Feature: Semantic Typed Config Product Surface
  Query semantic dotted config paths with 6-tier precedence, derived coherence, TOML files, and async task isolation.

  Scenario: Resolve 6-tier precedence across defaults, config.toml, local.toml, env, overrides, and context scope
    Given a valid TOML config file setting chatgpt.out_dir to "/toml/out"
    And a sibling local.toml file setting chatgpt.out_dir to "/local/out"
    When I resolve chatgpt.out_dir across default, config.toml, local.toml, env, override, and context scope tiers
    Then each higher tier shadows the lower tier in strict order

  Scenario: Derived semantic paths stay coherent under context scope
    Given the shared contextual config surface
    When I scope paths.data_dir to "/scoped/data"
    Then chatgpt.profile_dir resolves to "/scoped/data/chatgpt-export/chrome-profile"
    And an explicit chatgpt.profile_dir override inside the scope wins over the derived path

  Scenario: Malformed TOML config file fails loudly
    Given a malformed TOML config file at the configured config path
    When I load config from that TOML file
    Then config loading raises a TOML decode error

  Scenario: Concurrent asyncio tasks isolate config scopes without bleeding
    Given the shared contextual config surface
    When two concurrent asyncio tasks scope chatgpt.out_dir to "/task-a" and "/task-b"
    Then each task observes only its own scoped value and the outer value stays unchanged
