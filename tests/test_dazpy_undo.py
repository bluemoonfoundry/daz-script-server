"""dazpy unit tests: UndoGroup batches the enclosed execute() calls into one script.

DAZ Studio 4 drops an undo group left open when a script ends, so a group
opened and closed in separate requests records nothing (bd dj0n). On Studio 6
the global beginUndo()/acceptUndo() record nothing even inside one script.
UndoGroup therefore defers every execute() inside the block and sends them as
one script wrapped in UndoStack.beginHold() ... UndoStack.accept().

Mock-based; no server or DAZ Studio required. The Node-backed tests run the
generated script with stub undo functions, and skip when node is not on PATH.
"""

import json
import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dazpy._undo import UndoGroup
from dazpy_fakes import mock_client

NODE = shutil.which("node")


def run_in_node(script: str) -> dict:
    """Evaluate *script* the way the server does (completion value of eval),
    with logging stubs for the undo functions. Returns calls/result/error."""
    harness = (
        "var calls = [];\n"
        "var UndoStack = {\n"
        "  beginHold: function(){ calls.push('begin'); },\n"
        "  accept: function(l){ calls.push('accept:' + l); },\n"
        "  cancel: function(){ calls.push('cancel'); }\n"
        "};\n"
        "function getArguments(){ return ['outer']; }\n"
        "var out = {calls: calls};\n"
        "try { out.result = eval(" + json.dumps(script) + "); }\n"
        "catch (e) { out.error = String(e && e.message !== undefined ? e.message : e); }\n"
        "console.log(JSON.stringify(out));\n"
    )
    proc = subprocess.run([NODE, "-e", harness], capture_output=True, text=True, timeout=30)
    if proc.returncode != 0:
        raise AssertionError(proc.stderr)
    return json.loads(proc.stdout)


class TestUndoGroupBatching(unittest.TestCase):
    def test_enclosed_calls_send_one_request(self):
        client = mock_client(None)
        with UndoGroup(client, "Move"):
            client.execute("a();")
            client.execute("b();")
        self.assertEqual(client.execute.call_count, 1)

    def test_nothing_is_sent_until_the_block_ends(self):
        client = mock_client(None)
        real_execute = client.execute
        with UndoGroup(client, "Move"):
            client.execute("a();")
            self.assertEqual(real_execute.call_count, 0)

    def test_empty_block_sends_nothing(self):
        client = mock_client(None)
        with UndoGroup(client, "Move"):
            pass
        client.execute.assert_not_called()

    def test_exception_in_block_discards_queued_calls(self):
        client = mock_client(None)
        with self.assertRaises(ValueError):
            with UndoGroup(client, "Move"):
                client.execute("a();")
                raise ValueError("boom")
        client.execute.assert_not_called()

    def test_execute_is_restored_after_the_block(self):
        client = mock_client(None)
        real_execute = client.execute
        with UndoGroup(client, "Move"):
            pass
        self.assertIs(client.execute, real_execute)

    def test_deferred_results_are_filled_after_commit(self):
        client = mock_client([1, "two"])
        with UndoGroup(client, "Move"):
            first = client.execute("1;")
            second = client.execute("'two';")
            self.assertIsNone(first.value)
        self.assertEqual(first.value, 1)
        self.assertEqual(second.value, "two")

    def test_nested_group_joins_the_outer_request(self):
        client = mock_client(None)
        with UndoGroup(client, "Outer"):
            client.execute("a();")
            with UndoGroup(client, "Inner"):
                client.execute("b();")
            client.execute("c();")
        self.assertEqual(client.execute.call_count, 1)
        script = client.execute.call_args[0][0]
        self.assertIn('UndoStack.accept("Outer")', script)
        self.assertNotIn("Inner", script)


class TestUndoGroupRealClient(unittest.TestCase):
    def test_real_client_posts_once_and_execute_is_restored(self):
        from unittest.mock import MagicMock
        from dazpy_fakes import sync_client

        client, session = sync_client()
        response = MagicMock(status_code=200)
        response.json.return_value = {"success": True, "result": [5], "output": []}
        session.post.return_value = response
        with UndoGroup(client, "Move"):
            r = client.execute("5;")
        self.assertEqual(session.post.call_count, 1)
        self.assertEqual(r.value, 5)
        self.assertNotIn("execute", vars(client))


@unittest.skipUnless(NODE, "node not on PATH")
class TestUndoGroupScript(unittest.TestCase):
    def _script(self, calls, label="Move"):
        client = mock_client(None)
        with UndoGroup(client, label):
            for script, args in calls:
                client.execute(script, args)
        return client.execute.call_args[0][0]

    def test_wraps_all_calls_in_one_undo_group(self):
        script = self._script([("calls.push('a');", None), ("calls.push('b');", None)])
        out = run_in_node(script)
        self.assertEqual(out["calls"], ["begin", "a", "b", "accept:Move"])

    def test_returns_each_scripts_completion_value(self):
        script = self._script([("1 + 1;", None), ("(function(){ return 'x'; })()", None)])
        self.assertEqual(run_in_node(script)["result"], [2, "x"])

    def test_each_call_sees_its_own_args(self):
        script = self._script([("getArguments()[0].n;", {"n": 1}),
                               ("getArguments()[0].n;", {"n": 2})])
        self.assertEqual(run_in_node(script)["result"], [1, 2])

    def test_failing_call_cancels_the_group_and_raises(self):
        script = self._script([("calls.push('a');", None), ("throw new Error('bad');", None),
                               ("calls.push('never');", None)])
        out = run_in_node(script)
        self.assertEqual(out["calls"], ["begin", "a", "cancel"])
        self.assertEqual(out["error"], "bad")

    def test_uses_undo_stack_not_global_undo_functions(self):
        # Studio 6's global beginUndo()/acceptUndo() record nothing.
        script = self._script([("1;", None)])
        self.assertNotIn("beginUndo", script)
        self.assertNotIn("acceptUndo", script)
        self.assertNotIn("cancelUndo", script)

    def test_label_is_escaped(self):
        script = self._script([("1;", None)], label='say "hi"')
        self.assertEqual(run_in_node(script)["calls"][-1], 'accept:say "hi"')


if __name__ == "__main__":
    unittest.main()
