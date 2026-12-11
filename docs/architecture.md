# Architecture

```mermaid
flowchart TD
  CLI[argparse CLI] --> Config[Central settings]
  CLI --> Detector[Environment detector]
  CLI --> Inspector[Read-only project inspector]
  Inspector --> UI[Designer XML parser]
  CLI --> Workspace[Workspace manager]
  CLI --> Integrity[SHA-256 integrity]
  CLI --> Runner[Controlled subprocess runner]
  Workspace --> Guard[Resolved path guard]
  Integrity --> Guard
```

The CLI is a presentation layer. Settings, inspection, parsing, command execution, workspace, and integrity modules expose reusable services. Inspection does not build or execute the target application. The path guard enforces application-level path boundaries; it does not provide an operating-system sandbox.
