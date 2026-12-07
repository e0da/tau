Feature: ChatGPT Export Domain & Atomic Bundler
  Linearize active conversation DAG branches and emit immutable atomic bundles.

  Scenario: Export active branch with attachment to an immutable atomic bundle
    Given a valid ChatGPT conversation payload with an inactive branch and a file attachment
    When I parse, linearize, render, and write the bundle atomically
    Then the bundle directory contains "capture.json", "transcript.md", and "manifest.json"
    And the rendered transcript preserves chronological active messages and omits the inactive branch
    And the manifest accounts for the referenced file attachment

  Scenario: Reject public share URLs before browser launch
    Given a public ChatGPT share URL "https://chatgpt.com/share/abc-123"
    When I parse the target conversation identifier
    Then target parsing fails with a share-link rejection error
