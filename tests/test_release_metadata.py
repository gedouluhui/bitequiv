from pathlib import Path
import tomllib
import unittest


ROOT = Path(__file__).resolve().parents[1]


class ReleaseMetadataTests(unittest.TestCase):
    def test_release_metadata_runtime_and_install_docs_match_current_version(self):
        project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
        version = project['version']
        import bitequiv
        self.assertEqual(bitequiv.__version__, version)
        self.assertEqual(project['urls']['Homepage'],
                         f'https://github.com/gedouluhui/bitequiv/releases/tag/v{version}')
        command = ('python -m pip install "https://github.com/gedouluhui/bitequiv/'
                   f'releases/download/v{version}/bitequiv-{version}-py3-none-any.whl"')
        for name in ('README.md', 'README.zh-CN.md'):
            with self.subTest(name=name):
                text = (ROOT / name).read_text(encoding='utf-8')
                self.assertIn(f'releases/download/v{version}/bitequiv-{version}-py3-none-any.whl', text)
                self.assertIn('python -m pip install .', text)
        changelog = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        self.assertIn(f'## {version} ', changelog)
        self.assertIn('## Unreleased', changelog)

    def test_release_tags_run_ci(self):
        workflow = (ROOT / '.github/workflows/ci.yml').read_text(encoding='utf-8')
        self.assertIn("tags:", workflow)
        self.assertIn("v*", workflow)


if __name__ == '__main__':
    unittest.main()
