"""Stdlib-only contract checks; never imports native helpers."""
import ast
import importlib.util
import pathlib
import unittest

PATH = pathlib.Path(__file__).with_name('privacy_cookie_native.py')
spec = importlib.util.spec_from_file_location('privacy_fixture', PATH)
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


class Contract(unittest.TestCase):
    def test_receipt_requires_executed_and_exact_nonce(self):
        self.assertTrue(fixture.valid_receipt({'case':'x','nonce':'n','executed':True}, 'x', 'n'))
        for value in (False, 1, 'true', None):
            self.assertFalse(fixture.valid_receipt({'case':'x','nonce':'n','executed':value}, 'x', 'n'))
        self.assertFalse(fixture.valid_receipt({'case':'x','nonce':'wrong','executed':True}, 'x', 'n'))

    def test_page_js_contract_and_balanced_syntax(self):
        html = fixture.page('normal_seed', 'synthetic-memory-nonce').decode()
        script = html.split('<script>')[1].split('</script>')[0]
        self.assertIn("fetch('/receipt'", script)
        self.assertIn('executed:true', script)
        self.assertIn("credentials:'include'", script)
        self.assertNotIn('document.cookie', script)
        # Lexical syntax check for this fixed generated script, ignoring strings.
        import tokenize, io
        # JS quotes here have Python-compatible delimiters; tokenize only strips strings.
        tokens = tokenize.generate_tokens(io.StringIO(script).readline)
        stack = []
        pairs = {')':'(', ']':'[', '}':'{'}
        for token in tokens:
            if token.type == tokenize.OP:
                if token.string in ('(', '[', '{'):
                    stack.append(token.string)
                elif token.string in pairs:
                    self.assertEqual(stack.pop(), pairs[token.string])
        self.assertEqual(stack, [])

    def test_source_guards_and_no_top_level_native_import(self):
        source = PATH.read_text()
        tree = ast.parse(source)
        for node in tree.body:
            if isinstance(node, ast.ImportFrom):
                self.assertNotIn(node.module, ('security_native', 'client'))
        self.assertEqual(source.count('canonicalize(self.path)'), 2)
        self.assertIn("socket.if_nameindex()", source)
        self.assertIn("'memory_saver': False", source)
        self.assertIn("'avtoobnovleniya': False", source)
        self.assertNotIn('clear_cookie', source)


if __name__ == '__main__':
    unittest.main()

class StageReceipt(unittest.TestCase):
    def test_wrong_stage_duplicate_nonce_and_extra_fields(self):
        from privacy_cookie_native import admit_receipt
        value={'case':'normal_seed','nonce':'synthetic','executed':True}
        self.assertTrue(admit_receipt(value,'normal_seed','synthetic',{}))
        self.assertFalse(admit_receipt(value,'private_seed','synthetic',{}))
        self.assertFalse(admit_receipt(value,'normal_seed','other',{}))
        self.assertFalse(admit_receipt(value,'normal_seed','synthetic',{'normal_seed':''}))
        self.assertFalse(admit_receipt(dict(value,extra=True),'normal_seed','synthetic',{}))
