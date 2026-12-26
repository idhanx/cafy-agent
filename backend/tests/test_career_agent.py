import json
import os
import unittest
from unittest.mock import MagicMock, patch

from backend import career_agent, llm
from backend.career_agent import ToolInputError, Workspace, clean_arguments, ungrounded_numbers

JOBS = [
    {"id": "1", "title": "Data Scientist", "company": "Example AI Ltd", "location": "London, UK", "description": "Python and Spark.",
     "extracted_skills": ["Python", "Spark", "Looker"], "visa_sponsored": True, "visa_sponsor_registered_names": ["Example AI Ltd"]},
    {"id": "2", "title": "Senior Data Scientist", "company": "Other Co", "location": "Leeds, UK", "description": "Spark. Look after data.",
     "extracted_skills": ["Spark", "Looker"], "visa_sponsored": False, "visa_sponsor_registered_names": []},
    {"id": "3", "title": "Graduate Engineer", "company": "Other Co", "location": "Leeds, UK", "description": "Go.",
     "extracted_skills": ["Go"], "visa_sponsored": False, "visa_sponsor_registered_names": []},
]
RESUME = {"skills": ["Python"], "target_roles": ["Data Scientist"], "years_of_experience": 1}


def says(text="", *calls):
    return llm.LLMReply(text, "test", "test", tool_calls=[
        {"id": f"c{i}", "function": {"name": n, "arguments": a}} for i, (n, a) in enumerate(calls)])


def workspace(**kw):
    kw.setdefault("jobs", JOBS)
    kw.setdefault("resume", RESUME)
    return Workspace(**kw)


class TestTools(unittest.TestCase):
    def test_search_filters_and_reports_the_exact_total(self):
        ws = workspace()
        self.assertEqual(career_agent.search_jobs(ws, keywords="data scientist")["total"], 2)
        self.assertEqual(career_agent.search_jobs(ws, keywords="data scientists", location="Leeds")["total"], 1)
        self.assertEqual(career_agent.search_jobs(ws, company="example ai", sponsor_only=True)["total"], 1)
        self.assertEqual(career_agent.search_jobs(ws, early_career=True)["jobs"][0]["title"], "Graduate Engineer")
        self.assertEqual(career_agent.search_jobs(ws, keywords="chef")["total"], 0)

    def test_skill_gaps_count_only_skills_written_in_the_listing(self):
        gaps = career_agent.analyze_skill_gaps(workspace())["skills_not_on_resume"]
        self.assertEqual(gaps, [{"skill": "Spark", "listings": 2}])

    def test_sponsor_check_separates_a_match_from_a_similar_name(self):
        ws = workspace(find_sponsors=lambda c: ["Example AI Ltd"] if c.startswith("Example") else [],
                       find_similar=lambda c: {"Barclays": ["Barclays Bank PLC"], "Linear": ["Linear Momentum Traders Limited"]}.get(c, []))
        self.assertEqual(career_agent.check_visa_sponsor(ws, "Example AI Ltd")["on_sponsor_register"], "yes")
        self.assertEqual(career_agent.check_visa_sponsor(ws, "Barclays")["registered_names"], ["Barclays Bank PLC"])
        self.assertIn("unclear", career_agent.check_visa_sponsor(ws, "Linear")["on_sponsor_register"])
        self.assertEqual(career_agent.check_visa_sponsor(ws, "Nobody")["on_sponsor_register"], "no match by name")

    def test_jobs_resolve_by_ref_or_by_title_and_company(self):
        ws = workspace()
        ref = career_agent.search_jobs(ws, company="Example")["jobs"][0]["ref"]
        self.assertEqual(ws.resolve(ref.lower())["id"], "1")
        self.assertEqual(ws.resolve("Senior Data Scientist at Other Co")["id"], "2")
        with self.assertRaises(ToolInputError):
            ws.resolve("J99")

    def test_arguments_are_checked_against_the_schema(self):
        self.assertEqual(clean_arguments("search_jobs", {"keywords": "x", "sponsor_only": "true", "location": None}),
                         {"keywords": "x", "sponsor_only": True})
        for name, args in (("delete_jobs", {}), ("search_jobs", {"salary": 1}), ("check_visa_sponsor", {}),
                           ("get_top_matches", {"limit": "many"}), ("search_jobs", "not json")):
            with self.subTest(name=name, args=args), self.assertRaises(ToolInputError):
                clean_arguments(name, args)

    def test_ungrounded_numbers(self):
        self.assertEqual(ungrounded_numbers("1. There are 1,204 jobs, 88% fit.", '{"total": 1204}'), {"88"})


class TestLoop(unittest.TestCase):
    def run_with(self, replies, ws=None, query="Question?", **kw):
        with patch("backend.career_agent.llm.chat", side_effect=replies) as chat:
            return career_agent.run(query, ws or workspace(), **kw), chat

    def test_runs_the_chosen_tool_and_feeds_the_result_back(self):
        result, chat = self.run_with([says("", ("search_jobs", {"keywords": "data scientist"})), says("Data Scientist at Example AI Ltd is 1 of 2.")])
        tool_message = chat.call_args_list[1].args[0][-1]
        self.assertEqual(tool_message["role"], "tool")
        self.assertEqual(json.loads(tool_message["content"])["total"], 2)
        self.assertEqual([s["tool"] for s in result.steps], ["search_jobs"])
        self.assertEqual(result.cards[0]["id"], "1")

    def test_matching_runs_only_when_a_tool_needs_it(self):
        match = MagicMock(return_value=[{**JOBS[0], "match_score": 90}])
        self.run_with([says("Hello.")], workspace(match=match))
        match.assert_not_called()
        self.run_with([says("", ("get_top_matches", {})), says("Data Scientist scores 90.")], workspace(match=match))
        match.assert_called_once()

    def test_bad_call_is_reported_to_the_model_instead_of_failing(self):
        result, chat = self.run_with([says("", ("no_such_tool", {})), says("Sorry, I cannot check that.")])
        self.assertIn("Unknown tool", chat.call_args_list[1].args[0][-1]["content"])
        self.assertFalse(result.steps[0]["ok"])

    def test_invented_number_gets_one_correction_and_is_then_flagged(self):
        result, _ = self.run_with([says("There are 77 jobs."), says("There are 2 jobs saved."), ], query="Do I have 2 saved jobs?")
        self.assertEqual(result.ungrounded, [])
        result, _ = self.run_with([says("There are 77 jobs."), says("There are 77 jobs.")])
        self.assertEqual(result.ungrounded, ["77"])

    def test_loop_is_bounded_and_the_last_turn_has_no_tools(self):
        looping = [says("", ("search_jobs", {"keywords": f"role{i}"})) for i in range(3)]
        result, chat = self.run_with(looping + [says("Nothing found.")], max_steps=3)
        self.assertEqual(result.model_calls, 4)
        self.assertIsNone(chat.call_args.kwargs["tools"])

    def test_repeated_call_ends_the_tool_phase(self):
        same = ("search_jobs", {"keywords": "data scientist"})
        result, chat = self.run_with([says("", same), says("", same), says("Two roles are open.")])
        self.assertEqual((result.model_calls, len(result.steps)), (3, 1))
        self.assertIsNone(chat.call_args.kwargs["tools"])

    def test_provider_failure_raises_agent_error(self):
        with self.assertRaises(career_agent.AgentError):
            self.run_with([llm.LLMError("down")])


class TestToolWireFormat(unittest.TestCase):
    HISTORY = [{"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "t", "arguments": {"a": 1}}}]},
               {"role": "tool", "tool_call_id": "c1", "tool_name": "t", "content": "{}"}]

    def call(self, env, body):
        response = MagicMock(status_code=200)
        response.json.return_value = body
        with patch.dict(os.environ, env), patch("backend.llm.requests.post", return_value=response) as post:
            return llm.chat(self.HISTORY, tools=career_agent.TOOLS), post.call_args.kwargs["json"]

    def test_groq_uses_json_string_arguments_and_call_ids(self):
        reply, sent = self.call({"LLM_PROVIDER": "groq", "GROQ_API_KEY": "k"}, {"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "x", "type": "function", "function": {"name": "search_jobs", "arguments": '{"keywords": "nurse"}'}}]}}]})
        self.assertEqual(sent["messages"][0]["tool_calls"][0]["function"]["arguments"], '{"a": 1}')
        self.assertEqual(sent["messages"][1]["tool_call_id"], "c1")
        self.assertEqual(reply.tool_calls[0]["function"]["arguments"], {"keywords": "nurse"})

    def test_ollama_output_is_constrained_to_a_tool_call_or_an_answer(self):
        reply, sent = self.call({"LLM_PROVIDER": "ollama"}, {"message": {
            "content": '{"tool": "search_jobs", "arguments": {"keywords": "nurse"}}'}})
        self.assertEqual(len(sent["format"]["anyOf"]), len(career_agent.TOOLS) + 1)
        self.assertNotIn("tools", sent)
        self.assertEqual([m["role"] for m in sent["messages"]], ["system", "assistant", "user"])
        self.assertEqual(reply.tool_calls[0]["function"], {"name": "search_jobs", "arguments": {"keywords": "nurse"}})
        reply, _ = self.call({"LLM_PROVIDER": "ollama"}, {"message": {"content": '{"answer": "Hello."}'}})
        self.assertEqual((reply.text, reply.tool_calls), ("Hello.", []))

    def test_ollama_cut_off_output_is_an_error(self):
        with self.assertRaises(llm.LLMError):
            self.call({"LLM_PROVIDER": "ollama"}, {"message": {"content": '{"answer": "Hel'}})


if __name__ == "__main__":
    unittest.main()
