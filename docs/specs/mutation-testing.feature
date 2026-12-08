Feature: Fast in-memory mutation testing engine

  Scenario: Generate semantic-core mutants in memory without disk writes
    Given a pure Python source module with arithmetic, comparison, and boolean expressions
    When I generate mutants for the module in memory
    Then mutants are produced for each comparison, boolean, and arithmetic operator
    And no shadow files are created on disk

  Scenario: Content-hashed cache reuses kills and invalidates on code or test changes
    Given a mutant evaluation cache entry for function "add" killed by test "test_add"
    When I look up the cache with identical function and test AST hashes
    Then the cache returns a hit with status "killed"
    When the function AST hash changes
    Then the cache returns a miss

  Scenario: Tiered scheduling kills fast without running slow tests
    Given a mutant covered by a 1ms fast test and a 500ms slow test
    When the fast test kills the mutant under tiered scheduling
    Then the mutant is reported as "killed"
    And the slow test is not executed

  Scenario: End-to-end mutant run reports killed, survived, and uncovered counts
    Given a small Python module with a well-tested function and an undertested branch
    When I run the mutation engine on that module
    Then the report records at least 1 killed mutant and at least 1 surviving mutant
    And every surviving mutant includes module, line number, function name, and operator description
