"""unittest ignores module-level test functions, so six contributed files once passed without ever running."""
import ast
from pathlib import Path
import unittest


class SuiteCollection(unittest.TestCase):
    def test_every_test_belongs_to_a_test_case(self):
        for path in sorted(Path(__file__).parent.glob("test_*.py")):
            body = ast.parse(path.read_text(encoding="utf-8")).body
            loose = [node.name for node in body if isinstance(node, ast.FunctionDef) and node.name.startswith("test")]
            self.assertEqual(loose, [], f"{path.name}: put these functions in a unittest.TestCase")


if __name__ == "__main__":
    unittest.main()
