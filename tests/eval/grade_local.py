"""Invoke agents-cli grading with a local-only SDK client.

agents-cli 1.16.0's SDK eagerly constructs an unused GCS client even for
local files and local metrics. Anonymous credentials avoid that ADC lookup;
the real Gemini judges still authenticate separately with the configured key.
No installed packages or global authentication settings are modified.
"""

import os
from pathlib import Path

import agentplatform
import yaml
from dotenv import load_dotenv
from google.agents.cli.eval import cmd_grade as grading
from google.auth.credentials import AnonymousCredentials

ROOT = Path(__file__).resolve().parents[2]


def main():
    os.chdir(ROOT)
    load_dotenv(ROOT / ".env")
    config_path = ROOT / "tests/eval/eval_config.yaml"
    config = yaml.safe_load(config_path.read_text())
    definitions = {m["name"]: m for m in config["custom_metrics"]}
    for name in config["metrics_to_run"]:
        metric = definitions[name]
        if metric.get("execution", "local") != "local" or not metric.get(
            "custom_function_file"
        ):
            raise ValueError("This adapter supports local custom metrics only")

    def local_client(**kwargs):
        return agentplatform.Client(
            project="local-evaluation",
            location="global",
            credentials=AnonymousCredentials(),
            # Fail closed if an SDK-managed evaluation request is attempted.
            http_options={"base_url": "http://127.0.0.1:1"},
        )

    original = grading.AgentPlatformClient
    grading.AgentPlatformClient = local_client
    try:
        grading.cmd_grade.main(
            args=[
                "--traces",
                "artifacts/traces/generated_traces.json",
                "--config",
                str(config_path),
                "--output",
                "artifacts/grade_results",
                "--qps",
                "2",
            ]
        )
    finally:
        grading.AgentPlatformClient = original


if __name__ == "__main__":
    main()
