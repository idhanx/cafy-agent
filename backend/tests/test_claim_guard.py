import json
import unittest

from backend.claim_guard import unsupported_facts

SOURCE = json.dumps({
    "experience": [{"title": "Backend Engineer", "company": "Acme Ltd", "dates": "2021 - 2024",
                    "bullets": ["Built Python services on EC2 and S3", "Reduced latency by 30%", "Worked in a team of twelve"]}],
    "education": [{"degree": "BSc Computer Science", "institution": "University of Leeds"}],
    "years_of_experience": 4,
})


class ClaimGuardTests(unittest.TestCase):
    def test_supported_rewrites_pass(self):
        for text in ("Cut service latency by 30%", "Collaborated in a 12-person team", "Backend engineer with 4 years of experience",
                     "Built Python services at Acme Ltd using S3", "BSc graduate from the University of Leeds", "Worked at Acme from 2021 to 2024"):
            with self.subTest(text=text):
                self.assertEqual(unsupported_facts(text, SOURCE), set())

    def test_new_facts_are_refused(self):
        for text in ("Cut latency by 45%", "Reduced costs by 30%", "Doubled throughput", "Worked in a team of thirty",
                     "Backend engineer at Google", "Senior backend engineer", "Head of Engineering", "Led the backend team",
                     "Holds an MSc", "Certified cloud practitioner", "Won a national prize", "Security cleared engineer"):
            with self.subTest(text=text):
                self.assertTrue(unsupported_facts(text, SOURCE))


if __name__ == "__main__":
    unittest.main()
