import asyncio
import json
import os
import textwrap
from pathlib import Path

from pr_agent.agent.pr_agent import response_language_instructions
from pr_agent.config_loader import get_settings
from pr_agent.git_providers.utils import apply_repo_settings
from pr_agent.tools.pr_reviewer import PRReviewer

url = "https://github.com/NeobiotechLabs/DynamicNavigation/pull/810"
apply_repo_settings(url)
settings = get_settings()
settings.config.publish_output = False
settings.config.publish_output_progress = False
settings.config.max_model_tokens = int(os.environ["BUDGET"])
settings.ignore.glob = []  # Original pre-811 review included both measurement files.
limits = {"openai/mimo-v2.6-flash": int(os.environ["FLASH"]), "openai/mimo-v2.6-pro": int(os.environ["PRO"])}
workflow = Path("/bench/global-review.yml").read_text()
source = textwrap.dedent(workflow.split("<<'PYTHON'\n", 1)[1].split("\n          PYTHON", 1)[0])
source = source.removesuffix("main()").replace("async with asyncio.timeout(150):", "settings.config.ai_timeout = limits[model]\n        async with asyncio.timeout(limits[model]):")
exec(compile(source, "review_telemetry", "exec"))
with response_language_instructions():
    review = PRReviewer(url, is_auto=True)
    assert review.git_provider.pr.head.sha == "4ed3019a285b10ef708c20aac90311188314a70a"
    assert len(review.git_provider.pr.get_files().get_page(0)) == 27
    asyncio.run(review.run())
    print("review_result " + json.dumps(dict(valid=bool(review.prediction and settings.get("data.artifact")), excluded=review.remaining_files_list, partial=review.partial_files_list)), flush=True)
