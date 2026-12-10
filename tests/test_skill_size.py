"""Skills stay short: each SKILL.md under its ceiling, so lessons are promoted as rules or checks, not appended as prose."""
import unittest
from pathlib import Path

SKILLS = Path(__file__).resolve().parent.parent / "skills"

# Word ceilings: no skill may grow past its size after the trim (orchestrate-issues was 2,595 words;
# team is capped by its own ticket). Lower a ceiling when a skill shrinks for good.
CEILINGS = {
    "orchestrate-issues": 1300,
    "team": 800,
    "grill-me": 968,
    "to-issues": 1905,
    "tdd": 1291,
}


class SkillSizeTests(unittest.TestCase):
    def test_every_skill_has_a_ceiling(self):
        found = {p.parent.name for p in SKILLS.glob("*/SKILL.md")}
        self.assertEqual(found, set(CEILINGS), "add a ceiling for each new skill (and remove it for a deleted one)")

    def test_skill_under_ceiling(self):
        for name, cap in CEILINGS.items():
            with self.subTest(skill=name):
                words = len((SKILLS / name / "SKILL.md").read_text().split())
                self.assertLessEqual(words, cap, f"{name}: {words} words > {cap}; promote a rule with a check instead")

    def test_front_matter(self):
        for name in CEILINGS:
            with self.subTest(skill=name):
                text = (SKILLS / name / "SKILL.md").read_text()
                self.assertTrue(text.startswith(f"---\nname: {name}\ndescription: "), name)


if __name__ == "__main__":
    unittest.main()
