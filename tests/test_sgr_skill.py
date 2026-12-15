"""Public skill admission and disposable installation controls."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

LAB = Path(__file__).resolve().parents[1]/'lab'
sys.path.insert(0, str(LAB))
try:
    import sgr_skill as skill
finally:
    sys.path.pop(0)


class Skill(unittest.TestCase):
    def test_install_in_new_profile_only(self):
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)/'profile'
            hashes = skill.stage(home)
            target = home/'skills'/skill.NAME
            self.assertEqual(set(hashes), {'SKILL.md', 'references/task-card.md'})
            text = (target/'SKILL.md').read_text()
            self.assertTrue(text.startswith('---\nname: sgr-evolution-lab\n'))
            self.assertIn('description: ', text)
            self.assertIn('references/task-card.md', text)
            self.assertLess(len(text.encode()), 3500)
            with self.assertRaises(FileExistsError):
                skill.stage(home)
            self.assertEqual((target/'SKILL.md').read_text(), text)

    def test_existing_or_linked_home_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            link = root/'link'
            link.symlink_to(root, target_is_directory=True)
            for path in [root, link]:
                with self.assertRaises(FileExistsError):
                    skill.stage(path)
            self.assertFalse((root/'skills').exists())

    def test_linked_parent_or_content_drift_makes_no_profile(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            link = root/'link'
            link.symlink_to(root, target_is_directory=True)
            with self.assertRaises(ValueError):
                skill.stage(link/'profile')
            (root/'SKILL.md').write_text('modified')
            with patch.object(skill, 'ROOT', root), self.assertRaises(ValueError):
                skill.stage(root/'profile')
            self.assertFalse((root/'profile').exists())
