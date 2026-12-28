"""Regression coverage for same-second deletes of files with identical names."""
from pathlib import Path

from base import PMCase


class TrashCollision(PMCase):
    def test_same_named_files_deleted_in_one_second_are_both_restorable(self):
        app = self.make_app()
        left = Path(self.home) / "left" / "shared.txt"
        right = Path(self.home) / "right" / "shared.txt"
        left.parent.mkdir()
        right.parent.mkdir()
        left.write_text("original from left", encoding="utf-8")
        right.write_text("original from right", encoding="utf-8")

        delete = app.registry.get("fs.delete").fn
        restore = app.registry.get("fs.restore").fn
        delete(path=str(left))
        delete(path=str(right))

        self.assertFalse(left.exists())
        self.assertFalse(right.exists())
        first = restore(name="shared.txt")
        second = restore(name="shared.txt")
        self.assertIn("Restored", first)
        self.assertIn("Restored", second)

        recovered = {
            p.read_text(encoding="utf-8")
            for p in (left, right, left.with_name("shared (restored).txt"),
                      right.with_name("shared (restored).txt"))
            if p.exists()
        }
        self.assertEqual(recovered, {"original from left", "original from right"})
