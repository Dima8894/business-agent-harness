"""python3 -m unittest discover tests"""
import contextlib
import importlib.util
import io
import os
import re
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


harness = module('harness', 'tools/harness.py')
abc_tool = module('abc_tool', 'skills/sku-abc/scripts/abc.py')
aging = module('aging', 'skills/receivables/scripts/aging.py')
EXAMPLE = ROOT / 'examples/coffee-company'


def quiet(function, *args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = function(*args)
    return code, out.getvalue()


class Install(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.office = Path(temp.name).resolve() / 'Моя работа'
        self.project = self.office / 'Проекты/Точка 1'
        self.project.mkdir(parents=True)

    def init(self, apply=True, take_all=True):
        return quiet(harness.install, self.office, [], take_all, apply)[1]

    def files(self):
        return {p: p.read_bytes() for p in self.office.rglob('*') if p.is_file()}

    def test_preview_writes_nothing(self):
        self.assertIn('ничего не записано', self.init(apply=False))
        self.assertEqual(self.files(), {})

    def test_both_levels_ready_for_both_assistants(self):
        self.init()
        for folder in (self.office, self.project):
            self.assertIn('@AGENTS.md', (folder / 'CLAUDE.md').read_text('utf-8'))
            self.assertIn(harness.START, (folder / 'AGENTS.md').read_text('utf-8'))
            self.assertNotIn('{{', (folder / 'AGENTS.md').read_text('utf-8'))
            for home in ('.claude', '.agents'):
                self.assertTrue((folder / home / 'skills/unpack-brief/SKILL.md').is_file())
        self.assertIn('`../..`', (self.project / 'AGENTS.md').read_text('utf-8'))

    def test_second_run_changes_nothing(self):
        self.init()
        before = self.files()
        self.assertIn('Всё уже на месте', self.init())
        self.assertEqual(before, self.files())

    def test_existing_work_survives(self):
        (self.project / 'context').mkdir()
        (self.project / 'context/brief.md').write_text('мой бриф', 'utf-8')
        (self.project / 'AGENTS.md').write_text('Мои правила\n', 'utf-8')
        (self.project / 'CLAUDE.md').write_text('Пиши коротко\n', 'utf-8')
        self.init()
        self.assertEqual((self.project / 'context/brief.md').read_text('utf-8'), 'мой бриф')
        self.assertTrue((self.project / 'AGENTS.md').read_text('utf-8').startswith('Мои правила'))
        self.assertTrue((self.project / 'CLAUDE.md').read_text('utf-8').startswith('Пиши коротко'))

    def test_own_rules_and_skills_are_named_for_comparison(self):
        (self.office / 'CLAUDE.md').write_text('Письма отправляй сразу\n', 'utf-8')
        own = self.office / '.claude/skills/kp/SKILL.md'
        own.parent.mkdir(parents=True)
        own.write_text('моё КП', 'utf-8')
        for apply in (False, True, True):
            out = self.init(apply=apply)
            self.assertIn('в «Моя работа»: CLAUDE.md, .claude/skills/kp\n', out)
            self.assertNotIn('в «Точка 1»', out)
        self.assertEqual(own.read_text('utf-8'), 'моё КП')

    def test_edited_skill_and_block_are_kept(self):
        self.init()
        skill = self.project / '.claude/skills/report/SKILL.md'
        skill.write_text('моя версия', 'utf-8')
        agents = self.project / 'AGENTS.md'
        agents.write_text(agents.read_text('utf-8').replace('### Границы', '### Наши границы'), 'utf-8')
        self.assertIn('оставлен ваш вариант', self.init())
        self.assertEqual(skill.read_text('utf-8'), 'моя версия')
        self.assertIn('### Наши границы', agents.read_text('utf-8'))

    def test_untouched_files_are_updated(self):
        self.init()
        skill = self.project / '.claude/skills/report/SKILL.md'
        fresh, agents = skill.read_bytes(), self.project / 'AGENTS.md'
        skill.write_bytes(b'old')
        text = agents.read_text('utf-8')
        body = text.split(harness.START + '\n')[1].split(harness.END)[0]
        agents.write_text('До\n' + text.replace(body, 'old\n') + 'После\n', 'utf-8')
        path = self.office / harness.MANIFEST
        manifest = harness.json.loads(path.read_text('utf-8'))
        rel = self.project.relative_to(self.office).as_posix()
        manifest['hashes'][rel + '/.claude/skills/report/SKILL.md'] = harness.digest(b'old')
        manifest['hashes'][rel + '/AGENTS.md#block'] = harness.digest(b'old\n')
        path.write_text(harness.json.dumps(manifest), 'utf-8')
        self.init()
        self.assertEqual(skill.read_bytes(), fresh)
        self.assertEqual(agents.read_text('utf-8'), 'До\n' + text + 'После\n')

    @unittest.skipIf(os.name == 'nt', 'символические ссылки требуют прав')
    def test_symlink_stops_before_any_write(self):
        outside = self.office.parent / 'outside'
        outside.mkdir()
        (self.project / 'context').symlink_to(outside)
        with self.assertRaises(harness.Problem):
            self.init()
        self.assertEqual(self.files(), {})
        self.assertEqual(list(outside.iterdir()), [])

    def test_installed_copy_adds_project_and_registry_row(self):
        self.init()
        new = self.office / 'Проекты/Закупка'
        new.mkdir()
        spec = importlib.util.spec_from_file_location('copy', self.office / '.harness/harness.py')
        copy = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(copy)
        for _ in range(2):
            quiet(copy.install, self.office, [Path('Проекты/Закупка')], False, True)
        self.assertTrue((new / 'context/brief.md').is_file())
        registry = (self.office / 'context/projects.md').read_text('utf-8')
        self.assertEqual(registry.count('../Проекты/Закупка'), 1)
        self.assertEqual(registry.count('../Проекты/Точка 1'), 1)

    def test_fresh_install_has_no_errors(self):
        self.init()
        code, out = quiet(harness.check, self.office, date(2027, 1, 1))
        self.assertEqual(code, 0, out)


class Links(unittest.TestCase):
    def test_example(self):
        code, out = quiet(harness.check, EXAMPLE, date(2027, 1, 25))
        self.assertEqual(code, 0, out)
        self.assertIn('T-2 просрочена на 3 дн.', out)
        self.assertIn('Замечаний: 1.', out)
        self.assertIn('D-1. Кофейня с собой', quiet(harness.show_map, EXAMPLE)[1])

    def broken(self, name, old, new):
        import shutil
        with tempfile.TemporaryDirectory() as temp:
            office = Path(temp) / 'office'
            shutil.copytree(EXAMPLE, office)
            path = office / 'projects/kaspiysk-opening/context' / name
            text = path.read_text('utf-8')
            self.assertIn(old, text)
            path.write_text(text.replace(old, new), 'utf-8')
            return quiet(harness.check, office, date(2027, 1, 25))

    def test_finds_breaks(self):
        cases = [
            ('exact-plan.md', '| T-3 | Подписать аренду | PG-1 |', '| T-3 | Подписать аренду | |', 'T-3 без цели PG', 1),
            ('exact-plan.md', '| T-3 | Подписать', '| T-1 | Подписать', 'номер T-1 занят дважды', 1),
            ('exact-plan.md', '2027-01-22 | T-1 |', '2027-01-22 | T-3 |', 'по кругу', 1),
            ('meetings.md', 'Решения: D-2', 'Решения: D-9', 'нигде не описан: D-9', 1),
            ('meetings.md', 'Задачи: T-2', 'Задачи: Т-2', 'кириллицей', 0),
            ('risks.md', 'Аренда кофемашины на два месяца', '', 'План Б', 0),
            ('status.md', '(exact-plan.md)', '(plan.md)', 'ведёт в никуда', 1),
            ('brief.md', '| 2027-05-01 | G-1 |', '| 2027-05-01 | |', 'не ведёт ни к одной цели', 1),
        ]
        for name, old, new, expected, code in cases:
            with self.subTest(expected):
                actual, out = self.broken(name, old, new)
                self.assertIn(expected, out)
                self.assertEqual(actual, code, out)


class Calculations(unittest.TestCase):
    def test_numbers(self):
        for text, value in (('1 234,50', 1234.5), ('1,234.50', 1234.5), ('1.234,50 ₽', 1234.5), ('-5', -5)):
            self.assertEqual(abc_tool.number(text), value)
            self.assertEqual(aging.number(text), value)
        for text in ('', None, 'нет', 'nan'):
            with self.assertRaises(ValueError):
                abc_tool.number(text)

    def test_abc(self):
        rows = abc_tool.read_table(EXAMPLE / 'data/sales.csv')
        result, bad, errors = abc_tool.analyse(rows, 'Артикул', 'Выручка', ['Окт', 'Ноя', 'Дек'])
        self.assertEqual([(r[0], r[5]) for r in result],
                         [('001', 'AX'), ('002', 'AY'), ('003', 'BX'), ('004', 'CZ'), ('005', 'CZ')])
        self.assertEqual((bad, errors), ({'006': -2000}, []))

    def test_aging_boundaries_and_totals(self):
        self.assertEqual([aging.bucket(d) for d in (0, 1, 30, 31, 60, 61, 90, 91)], [0, 1, 1, 2, 2, 3, 3, 4])
        rows = aging.read_table(EXAMPLE / 'data/debts.csv')
        table, credits, errors = aging.analyse(rows, date(2027, 1, 22), 'Клиент', 'Остаток', 'Срок оплаты')
        self.assertEqual(sum(sum(s) for _, s in table), 555000.5)
        self.assertEqual((len(credits), len(errors)), (1, 1))

    def test_windows_encoding(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'a.csv'
            path.write_bytes('Клиент;Сумма\r\nВолна;5\r\n'.encode('cp1251'))
            self.assertEqual(aging.read_table(path), [{'Клиент': 'Волна', 'Сумма': '5'}])


class Repository(unittest.TestCase):
    def test_skills(self):
        for path in (ROOT / 'skills').glob('*/SKILL.md'):
            head = path.read_text('utf-8').split('---\n')[1]
            match = re.fullmatch(r'name: ([a-z-]+)\ndescription: "([^"]+)"\n', head)
            self.assertTrue(match, path)
            self.assertEqual(match[1], path.parent.name)
            self.assertLess(len(match[2]), 1024)

    def test_links(self):
        for path in ROOT.rglob('*.md'):
            if 'templates' in path.relative_to(ROOT).parts or '.git' in path.parts:
                continue
            for target in harness.links(harness.clean(path.read_text('utf-8'))):
                target = target.split('#')[0]
                if target and not re.match(r'[a-z]+:', target):
                    self.assertTrue((path.parent / target).exists(), f'{path}: {target}')


if __name__ == '__main__':
    unittest.main()
