# footprint-map — shared instructions for agents

Frigate detections → positions on a plan of the grounds → people followed from camera to camera. See [docs/design.md](docs/design.md).

- **This repository is public.** Commits, branches, issues, pull requests, comments, logs and earlier versions of an edited text can be read by anyone, and mostly cannot be taken back. Never write in them a real passage (date, time, who, which car), a habit or an absence, what a camera of a real home misses, its layout, its network, its paths or its services. Tell the cause, the fix and overall measures; what comes from a real home stays outside.
- **Generic.** No address, plan, image, camera position or track of a real home in this repository, its tests, its issues or its history. A site is configuration, kept elsewhere; tests use the invented site of `examples/`.
- **Read-only on Frigate.** No image is stored: positions and times only, and the colour of a car as three numbers. How people look is compared in memory only, when asked for (`--look`), and only where places do not tell two of them apart.
- Decision order: REUSE → REPLACE → SIMPLIFY → IMPLEMENT. Standard library first; a dependency needs a demonstrated need, and those of `look.py` stay in the image `-look`.
- Every delay, threshold and speed is a documented setting with a default, never a value in the code.
- A fix starts with a test that reproduces the defect. A result on invented walks proves nothing about real tracks: say which one was run.
- Documentation and issues in English, changed with the code. Diagrams in Mermaid, in `docs/`.
- Commits and pull request titles: English Conventional Commits.
