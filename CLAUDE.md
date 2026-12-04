# llm-toolbox: notes for agents

[README.md](README.md) says what each skill and tool is for and how `install.py` links them. Its Checks section has the command to run before committing.

Run tests through `./t` (`heavy --few-seconds -- ./t test_x.py -k name`), never bare `pytest`: only `./t` brings the pinned pytest-xdist that `pytest.ini`'s `-n` needs.

[CODING_STANDARDS.md](CODING_STANDARDS.md) holds the rules a review applies to this repo's tools, tests and skills.

[docs/design.md](docs/design.md) holds the settled decisions about how the tools behave, with their evidence, and the alternatives tried and dropped. Read a tool's entries before changing how it behaves.
