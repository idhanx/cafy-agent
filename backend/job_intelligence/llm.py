"""Optional AI interpretation of a role. Always labelled as interpretation by the caller."""
import json
import re
from typing import Any, Dict, Optional

from .. import llm


def interpret_role(job: Dict[str, Any], role: Dict[str, Any]) -> Optional[Dict[str, str]]:
    if not llm.provider():
        return None
    system = ("You explain a job posting to a candidate in plain language. Use ONLY the posting text provided; do not add facts about the "
              "company, salary, tools or process that are not in it. Reply with JSON: {\"typical_day\": string (2-4 sentences, hedged with 'likely'), "
              "\"why_role_exists\": string (1-2 sentences, hedged)}.")
    user = f"Title: {job.get('title')}\nCompany: {job.get('company')}\nPosting:\n{(job.get('description') or '')[:5000]}"
    try:
        text = llm.chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                        json_mode=True, max_tokens=500, timeout=(5, 25)).text
    except llm.LLMError:
        return None
    m = re.search(r"\{.*\}", text, re.S)
    data = json.loads(m.group(0)) if m else {}
    out = {k: str(data[k]).strip() for k in ("typical_day", "why_role_exists") if data.get(k)}
    return out or None
