# Joseph Balikuddembe: CS 499 Capstone ePortfolio

Open `index.html` (published via GitHub Pages) for the portfolio, starting with the professional self-assessment.

| Folder | Contents |
|---|---|
| `self-assessment/` | Professional self-assessment (Word) |
| `narratives/` | Milestone 2, 3, 4 narratives (Word) |
| `original/` | Original CS 350 thermostat code |
| `enhanced/thermostat-oop/` | Category 1: software design (OOP refactor) |
| `enhanced/thermostat-scheduler/` | Category 2: algorithms (min-heap event scheduler, 14 tests) |
| `enhanced/telemetry/`, `enhanced/infra/` | Category 3: databases (DynamoDB telemetry store, analytics Lambda, IAM, deploy scripts) |
| `enhanced/tests/` | 125 pytest tests (includes the 19 Category 1 tests) |

Run: `cd enhanced && python -m pytest tests -v` (needs `pytest`, `jsonschema`), and `cd enhanced/thermostat-scheduler && python -m pytest`.

Generative AI use is acknowledged in the self-assessment and Milestone 4 narrative.
