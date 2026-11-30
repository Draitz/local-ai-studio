"""Execute installed path calculation only. No Comfy imports, tensors, or image writes."""
import ast
import logging
import os
from pathlib import Path
import random
import re
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

COMFY = Path(r'D:\AI\apps\comfyui')


def extract(path, class_name=None, methods=()):
    tree = ast.parse(path.read_text(encoding='utf-8-sig'))
    if class_name:
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == class_name)
        body = [n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in methods]
        # The original methods are unchanged; strip unrelated framework inheritance.
        node = ast.ClassDef(name=class_name, bases=[], keywords=[], body=body, decorator_list=[])
        ast.copy_location(node, cls)
        body = [node]
    else:
        body = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in methods]
    module = ast.fix_missing_locations(ast.Module(body=body, type_ignores=[]))
    return compile(module, str(path), 'exec', flags=__import__('__future__').annotations.compiler_flag)


class Calculated(Exception):
    pass


class SaverPathTests(unittest.TestCase):
    def setUp(self):
        self.output = r'D:\AI\outputs'
        self.captured = []
        folder_namespace = {'os': SimpleNamespace(path=os.path, listdir=lambda _: []), 'time': time, 'logging': logging}
        exec(extract(COMFY/'folder_paths.py', methods=('get_save_image_path', 'is_within_directory')), folder_namespace)

        def calculate(prefix, root, width, height):
            result = folder_namespace['get_save_image_path'](prefix, root, width, height)
            self.captured.append(result[0])
            raise Calculated()
        folder_paths = SimpleNamespace(get_output_directory=lambda: self.output,
            get_temp_directory=lambda: r'D:\AI\apps\comfyui\temp', get_save_image_path=calculate)
        self.ns = {'folder_paths': folder_paths, 'random': random}
        exec(extract(COMFY/'nodes.py', 'SaveImage', ('__init__', 'save_images')), self.ns)
        # PreviewImage retains its original SaveImage inheritance in this isolated fixture.
        tree = ast.parse((COMFY/'nodes.py').read_text(encoding='utf-8'))
        preview = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == 'PreviewImage')
        exec(compile(ast.Module(body=[preview], type_ignores=[]), 'PreviewImage fixture', 'exec'), self.ns)
        exec(extract(COMFY/'comfy_extras/nodes_images.py', 'SaveImageAdvanced', ('execute',)), self.ns)
        exec(extract(COMFY/'custom_nodes/ComfyUI-Easy-Use/py/nodes/image.py', 'imageSaveSimple', ('save',)), self.ns)
        self.images = [SimpleNamespace(shape=(8, 8, 3))]

    def test_core_global_root_and_subfolder(self):
        with self.assertRaises(Calculated): self.ns['SaveImage']().save_images(self.images, 'test/sub/image')
        self.assertEqual(Path(self.captured[0]), Path(self.output)/'test/sub')

    def test_advanced_global_root(self):
        with self.assertRaises(Calculated):
            self.ns['SaveImageAdvanced'].execute(self.images, 'advanced/image', {'format': 'png', 'bit_depth': '8'})
        self.assertEqual(Path(self.captured[0]), Path(self.output)/'advanced')

    def test_easy_save_global_root_and_preview_temp(self):
        with self.assertRaises(Calculated): self.ns['imageSaveSimple']().save(self.images, 'easy/image', False)
        self.assertEqual(Path(self.captured[0]), Path(self.output)/'easy')
        with self.assertRaises(Calculated): self.ns['imageSaveSimple']().save(self.images, 'preview/image', True)
        self.assertEqual(Path(self.captured[1]), COMFY/'temp/preview')

    def test_core_rejects_absolute_and_traversal_before_write(self):
        for prefix in [r'D:\AI\outside\image', '../outside/image']:
            with self.assertRaisesRegex(Exception, 'outside the output'):
                self.ns['SaveImage']().save_images(self.images, prefix)
        self.assertEqual(self.captured, [])

    def was_destination(self, output_path):
        path = COMFY/'custom_nodes/was-node-suite-comfyui/WAS_Node_Suite.py'
        ns = {'time': time, 're': re}
        exec(extract(path, 'TextTokens', ('format_time', 'parseTokens')), ns)
        # Original constructor touches GPU/WDB; supply only token state needed by parseTokens.
        def tokens_init(instance): instance.tokens = {}; instance.custom_tokens = {}
        ns['TextTokens'].__init__ = tokens_init
        def listdir(target):
            self.captured.append(os.path.abspath(target)); raise Calculated()
        ns.update(os=SimpleNamespace(path=SimpleNamespace(**{name: getattr(os.path, name) for name in ('isabs', 'join', 'basename')}, exists=lambda _: True),
            listdir=listdir, makedirs=Mock(side_effect=AssertionError('No directory write'))), comfy_paths=SimpleNamespace(output_directory=self.output))
        exec(extract(path, 'WAS_Image_Save', ('was_save_images',)), ns)
        saver = ns['WAS_Image_Save'](); saver.output_dir = self.output
        with self.assertRaises(Calculated): saver.was_save_images(self.images, output_path=output_path)
        ns['os'].makedirs.assert_not_called()
        return Path(self.captured[-1])

    def test_was_current_relative_date_target_uses_global_root(self):
        target = self.was_destination('[time(%Y-%m-%d)]kreaSNOFS')
        self.assertEqual(target.parent, Path(self.output))
        self.assertTrue(target.name.endswith('kreaSNOFS'))

    def test_was_default_target_uses_global_root(self):
        self.assertEqual(self.was_destination(''), Path(self.output))

    def test_was_current_absolute_date_target_is_inside_outputs(self):
        target = self.was_destination(r'D:\AI\outputs\Krea2\[time(%Y-%m-%d)]')
        self.assertEqual(target.parent, Path(self.output)/'Krea2')
        self.assertEqual(target.name, time.strftime('%Y-%m-%d'))

    def test_was_absolute_and_traversal_can_escape_global_root(self):
        self.assertEqual(self.was_destination(r'D:\AI\outside'), Path(r'D:\AI\outside'))
        self.assertEqual(self.was_destination('../outside'), Path(r'D:\AI\outside'))


if __name__ == '__main__': unittest.main()
