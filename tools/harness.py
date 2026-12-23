#!/usr/bin/env python3
"""Встраивает документы и навыки в рабочие папки и проверяет связи между ними.

  harness.py init ПАПКА [--project ПАПКА ...] [--all] [--apply]
  harness.py add ПАПКА ПРОЕКТ [--apply]
  harness.py check ПАПКА [--today ГГГГ-ММ-ДД]
  harness.py map ПАПКА

Без --apply команды init и add только показывают план.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import unicodedata
from datetime import date
from pathlib import Path
from urllib.parse import unquote

HERE = Path(__file__).resolve().parent
KIT = HERE if (HERE / 'templates').is_dir() else HERE.parent
START = '<!-- business-agent-harness:start -->'
END = '<!-- business-agent-harness:end -->'
MANIFEST = '.harness/manifest.json'
CONTAINERS = {'projects', 'проекты'}
SKIP = {'context', 'skills', 'node_modules', 'venv', 'archive', 'архив', '__pycache__'}
CODEX_LIMIT = 32 * 1024


class Problem(Exception):
    pass


def digest(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    try:
        return path.read_bytes().decode('utf-8-sig')
    except UnicodeDecodeError:
        raise Problem(f'Файл не в UTF-8, не трогаю: {path}')


# ---------- установка ----------

class Plan:
    """Сначала собирает все изменения, потом пишет. Ошибка до записи ничего не меняет."""

    def __init__(self, office):
        self.office = office
        self.writes, self.notes = {}, []
        path = office / MANIFEST
        self.manifest = json.loads(read(path)) if path.is_file() else {'projects': [], 'hashes': {}}

    def key(self, path):
        return relative(path, self.office)

    def guard(self, path, base):
        """Не пишем через символические ссылки внутри рабочей папки."""
        for part in [path, *path.parents]:
            if part == base:
                return
            if part.is_symlink():
                raise Problem(f'Путь проходит через символическую ссылку: {part}')

    def put(self, path, data, action):
        self.writes[path] = (data, action)

    def once(self, path, data, base):
        """Документы человека: создаём, если их нет, и больше не трогаем."""
        self.guard(path, base)
        if not path.exists():
            self.put(path, data, 'создать')

    def managed(self, path, data, base):
        """Файлы набора: обновляем, пока человек их не менял."""
        self.guard(path, base)
        key, new = self.key(path), digest(data)
        if path.exists():
            current = digest(path.read_bytes())
            if current == new:
                self.manifest['hashes'][key] = new
                return
            if self.manifest['hashes'].get(key) != current:
                self.notes.append(f'оставлен ваш вариант: {key}')
                return
            self.put(path, data, 'обновить')
        else:
            self.put(path, data, 'создать')
        self.manifest['hashes'][key] = new

    def block(self, path, body, base):
        """Правила набора живут между метками, текст вокруг них принадлежит человеку."""
        self.guard(path, base)
        key, new = self.key(path) + '#block', digest(body.encode())
        section = f'{START}\n{body}{END}\n'
        if not path.exists():
            text, action = section, 'создать'
        else:
            old = read(path)
            counts = old.count(START), old.count(END)
            if counts == (0, 0):
                text, action = old.rstrip() + '\n\n' + section, 'дополнить'
            elif counts == (1, 1) and old.index(START) < old.index(END):
                head, rest = old.split(START)
                inner, tail = rest.split(END)
                inner = inner.replace('\r\n', '\n')[1:]
                if inner == body:
                    self.manifest['hashes'][key] = new
                    return
                if self.manifest['hashes'].get(key) != digest(inner.encode()):
                    self.notes.append(f'оставлен ваш вариант блока: {self.key(path)}')
                    return
                text, action = head + section.rstrip('\n') + tail, 'обновить'
            else:
                raise Problem(f'Метки набора повреждены, исправьте вручную: {path}')
        self.put(path, text.encode(), action)
        self.manifest['hashes'][key] = new
        if len(text.encode()) > CODEX_LIMIT:
            self.notes.append(f'{self.key(path)} больше 32 КиБ: Codex по умолчанию прочитает не всё')

    def claude(self, folder):
        path = folder / 'CLAUDE.md'
        if path.is_symlink() and path.resolve() == (folder / 'AGENTS.md').resolve():
            return
        self.guard(path, folder)
        old = read(path) if path.exists() else ''
        if not re.search(r'(?m)^\s*@(\./)?AGENTS\.md\s*$', old):
            text = (old.rstrip() + '\n\n' if old.strip() else '') + '@AGENTS.md\n'
            self.put(path, text.encode(), 'дополнить' if path.exists() else 'создать')

    def compare(self, folder):
        """Подсказывает, какие правила и навыки человека надо сверить с набором до записи."""
        ours, found = {p.name for p in (KIT / 'skills').iterdir()}, []
        for name in ('AGENTS.md', 'CLAUDE.md', 'CLAUDE.local.md', 'AGENTS.override.md'):
            path = folder / name
            if path.is_file():
                text = re.sub(re.escape(START) + '.*?' + re.escape(END), '', read(path), flags=re.S)
                if re.sub(r'(?m)^\s*@(\./)?AGENTS\.md\s*$', '', text).strip():
                    found.append(name)
        for home in ('.claude/skills', '.agents/skills'):
            if (folder / home).is_dir():
                found += [f'{home}/{p.name}' for p in sorted((folder / home).iterdir())
                          if (p / 'SKILL.md').is_file() and p.name not in ours]
        if found:
            self.notes.append(f'сверьте с набором ваши правила и навыки в «{folder.name}»: ' + ', '.join(found))

    def folder(self, folder, kind, values):
        self.compare(folder)
        for source in sorted((KIT / 'templates' / kind / 'context').glob('*.md')):
            self.once(folder / 'context' / source.name, fill(read(source), values).encode(), folder)
        self.block(folder / 'AGENTS.md', fill(read(KIT / 'templates' / kind / 'AGENTS.md'), values), folder)
        self.claude(folder)
        for source in payload('skills'):
            for home in ('.claude', '.agents'):
                self.managed(folder / home / source, (KIT / source).read_bytes(), folder)

    def register(self, projects):
        path = self.office / 'context/projects.md'
        text = self.writes[path][0].decode() if path in self.writes else read(path)
        rows = ''
        for project in projects:
            rel = relative(project, self.office)
            if not registered(text, rel):
                link = rel if os.path.isabs(rel) else '../' + rel
                name = project.name.replace('|', '\\|')
                rows += f'| {name} | [{name}](<{link}>) | [заполнить] | [заполнить] | [заполнить] |\n'
        if not rows:
            return
        header = re.search(r'(?m)^\|\s*Проект\s*\|\s*Папка\s*\|.*\n\|[ :|-]+\|[ \t]*(\r?\n|\Z)', text)
        if not header:
            self.notes.append('в context/projects.md нет таблицы набора: добавьте проекты сами')
            return
        head = text[:header.end()]
        text = head + ('' if head.endswith('\n') else '\n') + rows + text[header.end():]
        self.put(path, text.encode(), 'создать' if not path.exists() else 'дополнить')

    def run(self, apply):
        for path, (_, action) in self.writes.items():
            if '/skills/' not in path.as_posix() and '/.harness/' not in path.as_posix():
                print(f'{action:9} {self.key(path)}')
        extra = sum('/skills/' in p.as_posix() or '/.harness/' in p.as_posix() for p in self.writes)
        if extra:
            print(f'и ещё навыки и служебные файлы: {extra}')
        for note in self.notes:
            print('внимание:', note)
        if not self.writes:
            print('Всё уже на месте.')
        if not apply:
            if self.writes:
                print('\nЭто план, ничего не записано. Чтобы применить, добавьте --apply')
            return
        for path, (data, _) in self.writes.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        path = self.office / MANIFEST
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(self.manifest, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        if self.writes:
            print('\nГотово. Откройте папку в Claude Code или Codex и напишите: «Начнём. Распакуй бриф под меня»')
        if any((p / '.git').exists() for p in [self.office, *self.office.parents]):
            print('Папка под git: добавьте context/me.md в .gitignore, это личный файл')


def fill(text, values):
    for name, value in values.items():
        text = text.replace('{{' + name + '}}', value)
    return text


def relative(path, base):
    try:
        return Path(os.path.relpath(path, base)).as_posix()
    except ValueError:  # другой диск в Windows
        return Path(path).as_posix()


def registered(text, rel):
    def same(value):  # macOS хранит «й» в именах двумя знаками
        return unicodedata.normalize('NFC', os.path.normpath(value))

    return any(same(rel) in (same(target), same(os.path.join('context', target))) for target in links(text))


def payload(*tops):
    for top in tops:
        for path in sorted((KIT / top).rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts and path.name != '.DS_Store':
                yield path.relative_to(KIT)


def discover(office):
    found = []
    for child in sorted(office.iterdir()):
        if not child.is_dir() or child.is_symlink() or child.name.startswith('.') or child.name.lower() in SKIP:
            continue
        if child.name.lower() in CONTAINERS:
            found += [p for p in sorted(child.iterdir())
                      if p.is_dir() and not p.is_symlink() and not p.name.startswith('.') and p.name.lower() not in SKIP]
        else:
            found.append(child)
    return found


def install(office, projects, take_all, apply):
    if not office.is_dir():
        raise Problem(f'Нет папки: {office}')
    if office == KIT or office in KIT.parents and KIT.name != '.harness':
        raise Problem('Скачанный набор лежит внутри выбранной папки. Перенесите его в другое место')
    plan = Plan(office)
    chosen = [office / p for p in plan.manifest['projects']]
    chosen += [p.resolve() if p.is_absolute() else (office / p).resolve() for p in projects]
    chosen += discover(office) if take_all else []
    unique = []
    for project in chosen:
        project = project.resolve()
        if not project.is_dir():
            if relative(project, office) in plan.manifest['projects']:
                plan.notes.append(f'папка проекта не найдена, убрана из списка: {project}')
                continue
            raise Problem(f'Нет папки проекта: {project}')
        if project == office or project in office.parents:
            raise Problem(f'Проект не может совпадать с оркестрационной папкой или содержать её: {project}')
        if project not in unique:
            unique.append(project)
    plan.folder(office, 'office', {})
    for project in unique:
        plan.folder(project, 'project', {'OFFICE': relative(office, project), 'PROJECT': project.name})
    plan.register(unique)
    plan.managed(office / '.harness/harness.py', Path(__file__).read_bytes(), office)
    for source in payload('templates', 'skills'):
        plan.managed(office / '.harness' / source, (KIT / source).read_bytes(), office)
    plan.manifest['projects'] = [relative(p, office) for p in unique]
    plan.run(apply)


# ---------- проверка связей ----------

HOME = {'G': ['goals'], 'PG': ['brief'], 'T': ['exact-plan'], 'D': ['decisions'], 'R': ['risks'],
        'P': ['stakeholders', 'people'], 'M': ['meetings'], 'S': ['sources', 'data-sources']}
ID = re.compile(r'(?<![\w:-])(PG|[GTDRPMS])-(\d+)(?!\w)')
CYRILLIC = re.compile(r'(?<![\w:-])([ТРМС])-(\d+)(?!\w)')
LATIN = dict(zip('ТРМС', 'TPMS'))
DONE = {'готово', 'отменена'}


def clean(text):
    text = re.sub(r'<!--.*?-->|```.*?```', '', text, flags=re.S)
    return re.sub(r'\[заполнить[^\]]*\]', '[заполнить]', text)  # номера в подсказках не ссылки


def links(text):
    for angle, plain in re.findall(r'\]\((?:<([^>]*)>|([^)\s]+))\)', text):
        yield unquote(angle or plain)


def ids(text, kind=None):
    return [f'{k}-{n}' for k, n in ID.findall(text or '') if kind in (None, k)]


def tables(text):
    """Строки всех таблиц в виде словарей «столбец: значение»."""
    header, rows = None, []
    lines = text.splitlines()
    for number, line in enumerate(lines):
        if not line.strip().startswith('|'):
            header = None
            continue
        cells = [c.strip() for c in re.split(r'(?<!\\)\|', line.strip().strip('|'))]
        if header is None:
            following = lines[number + 1] if number + 1 < len(lines) else ''
            header = cells if re.fullmatch(r'[\s|:-]+', following or 'x') else None
        elif not re.fullmatch(r'[\s|:-]+', line):
            rows.append(dict(zip(header, cells)))
    return rows


def day(text):
    try:
        return date.fromisoformat((text or '').strip())
    except ValueError:
        return None


def empty(text):
    return not (text or '').strip(' .—-') or '[заполнить' in text


class Folder:
    def __init__(self, path, name):
        self.path, self.name = path, name
        self.text, self.found, self.defined, self.duplicates = {}, [], {}, []
        for file in sorted((path / 'context').glob('*.md')):
            text = clean(read(file))
            if CYRILLIC.search(text):
                self.warn(file.name, 'номера набраны кириллицей, замените на латиницу: ' +
                          ', '.join(sorted({m.group() for m in CYRILLIC.finditer(text)})))
            self.text[file.stem] = CYRILLIC.sub(lambda m: f'{LATIN[m[1]]}-{m[2]}', text)
        for kind, stems in HOME.items():
            for stem in stems:
                for item, row in self.items(stem, kind):
                    if item in self.defined:
                        self.error(stem + '.md', f'номер {item} занят дважды')
                    self.defined[item] = row

    def items(self, stem, kind):
        text = self.text.get(stem, '')
        for row in tables(text):
            first = row.get('ID', '')
            if re.fullmatch(kind + r'-\d+', first):
                yield first, row
        for match in re.finditer(r'(?m)^#{2,4} (' + kind + r'-\d+)\b(.*)\n((?:(?!^#).*\n?)*)', text):
            row = {'Название': match[2].strip(' .:')}
            row.update(re.findall(r'(?m)^- ([^:\n]+):[ \t]*(.*)$', match[3]))
            yield match[1], row

    def of(self, kind):
        return {k: v for k, v in self.defined.items() if k.startswith(kind + '-')}

    def error(self, file, message):
        self.found.append(('ошибка', file, message))

    def warn(self, file, message):
        self.found.append(('внимание', file, message))

    def common(self, kind):
        for source in (KIT / 'templates' / kind / 'context').glob('*.md'):
            if source.stem not in self.text:
                self.error(source.name, 'файла нет')
        for stem, text in self.text.items():
            for target in links(text):
                target = target.split('#')[0]
                if target and not re.match(r'[a-z]+:', target) and not (self.path / 'context' / target).exists():
                    self.error(stem + '.md', f'ссылка ведёт в никуда: {target}')


def check_project(folder, goals, today):
    folder.common('project')
    results, tasks, risks = folder.of('PG'), folder.of('T'), folder.of('R')
    if not results:
        folder.warn('brief.md', 'нет целей проекта: распакуйте бриф')
    known = set(folder.defined) | set(goals or {})
    for stem, text in folder.text.items():
        lost = sorted({i for i in ids(text) if i not in known and not (goals is None and i.startswith('G-'))})
        if lost:
            folder.error(stem + '.md', 'номер упомянут, но нигде не описан: ' + ', '.join(lost))
    for item, row in results.items():
        if not ids(row.get('Ведёт к'), 'G'):
            folder.error('brief.md', f'{item} не ведёт ни к одной цели G')
        if empty(row.get('Показатель')) or empty(row.get('Нужно')) or not day(row.get('Срок')):
            folder.warn('brief.md', f'{item}: нужны показатель, значение и срок в виде 2027-02-20')
        if tasks and not any(item in ids(t.get('Цель')) for t in tasks.values()):
            folder.warn('exact-plan.md', f'к цели {item} не ведёт ни одна задача')
    for item, row in tasks.items():
        status, due = row.get('Статус', '').lower(), day(row.get('Срок'))
        if not ids(row.get('Цель'), 'PG'):
            folder.error('exact-plan.md', f'{item} без цели PG')
        if status in DONE:
            continue
        if empty(row.get('Ответственный')):
            folder.warn('exact-plan.md', f'{item} без ответственного')
        if not due:
            folder.warn('exact-plan.md', f'{item}: нет срока в виде 2027-02-20')
        elif due < today:
            folder.warn('exact-plan.md', f'{item} просрочена на {(today - due).days} дн.')
        for before in ids(row.get('После'), 'T'):
            previous = tasks.get(before, {})
            ends, starts = day(previous.get('Срок')), day(row.get('Начало'))
            if ends and starts and starts < ends and previous.get('Статус', '').lower() not in DONE:
                folder.warn('exact-plan.md', f'{item} начинается раньше, чем закончится {before}')
    loop = cycle({k: ids(v.get('После'), 'T') for k, v in tasks.items()})
    if loop:
        folder.error('exact-plan.md', 'задачи ждут друг друга по кругу: ' + ' → '.join(loop))
    for item, row in risks.items():
        if row.get('Статус', '').lower() == 'закрыт':
            continue
        if not ids(row.get('Цель'), 'PG'):
            folder.warn('risks.md', f'{item} не связан с целью PG')
        for column in ('Признак', 'План Б', 'Ответственный'):
            if empty(row.get(column)):
                folder.warn('risks.md', f'{item}: пусто в столбце «{column}»')
    for item, row in folder.of('D').items():
        for field in ('Цель', 'Почему'):
            if empty(row.get(field)):
                folder.warn('decisions.md', f'{item}: не заполнено «{field}»')
    updated = re.search(r'На дату:\s*(\S+)', folder.text.get('status', ''))
    updated = day(updated[1]) if updated else None
    if updated and (today - updated).days > 7:
        folder.warn('status.md', f'не обновлялся {(today - updated).days} дн.')


def cycle(graph):
    state, path = {}, []

    def visit(node):
        state[node] = 1
        path.append(node)
        for following in graph.get(node, []):
            if state.get(following) == 1:
                return path[path.index(following):] + [following]
            if following in graph and following not in state:
                found = visit(following)
                if found:
                    return found
        path.pop()
        state[node] = 2

    for node in graph:
        if node not in state:
            found = visit(node)
            if found:
                return found


def load(path):
    """Оркестрационная папка с проектами или один проект без неё."""
    if not (path / 'context').is_dir():
        raise Problem(f'Здесь нет папки context: {path}')
    if not (path / 'context/goals.md').is_file():
        return None, [Folder(path, path.name)]
    manifest = path / MANIFEST
    names = json.loads(read(manifest))['projects'] if manifest.is_file() else \
        [relative(p, path) for p in discover(path) if (p / 'context/brief.md').is_file()]
    office = Folder(path, 'Оркестрационная папка')
    projects = []
    for name in names:
        if (path / name / 'context').is_dir():
            projects.append(Folder((path / name).resolve(), name))
        else:
            office.error('projects.md', f'нет папки проекта или его context: {name}')
        if not registered(office.text.get('projects', ''), name):
            office.warn('projects.md', f'проекта нет в реестре: {name}')
    return office, projects


def check(path, today):
    office, projects = load(path)
    goals = office.of('G') if office else None
    if office:
        office.common('office')
        if not goals:
            office.warn('goals.md', 'нет ни одной цели: начните с навыка unpack-brief')
        used = {g for p in projects for row in p.of('PG').values() for g in ids(row.get('Ведёт к'), 'G')}
        for goal in goals:
            if goal not in used:
                office.warn('goals.md', f'на цель {goal} не работает ни один проект')
        for stem, text in office.text.items():
            lost = sorted(set(ids(text, 'G')) - set(goals))
            if lost:
                office.error(stem + '.md', 'цель упомянута, но не описана: ' + ', '.join(lost))
    for project in projects:
        check_project(project, goals, today)
    errors = total = 0
    for folder in ([office] if office else []) + projects:
        if folder.found:
            print(f'\n{folder.name}')
        for level, file, message in sorted(folder.found, key=lambda f: f[0] != 'ошибка'):
            print(f'  {level}: {file}: {message}')
            total += 1
            errors += level == 'ошибка'
    print(f'\nОшибок: {errors}. Замечаний: {total - errors}. Проверены номера, ссылки и сроки, но не смысл.')
    return 1 if errors else 0


def show_map(path):
    office, projects = load(path)
    goals = office.of('G') if office else {}
    links_up = {g for p in projects for r in p.of('PG').values() for g in ids(r.get('Ведёт к'), 'G')}
    for goal in [*goals, *sorted(links_up - set(goals))]:
        print(f'{goal}. {goals.get(goal, {}).get("Цель", "(описана в оркестрационной папке)" if not office else "(не описана)")}')
        for project in projects:
            for item, row in project.of('PG').items():
                if goal not in ids(row.get('Ведёт к'), 'G'):
                    continue
                print(f'  {project.name} / {item}. {row.get("Результат", "")}')
                for kind, title in (('T', 'Задача'), ('D', 'Название'), ('R', 'Что может случиться')):
                    for key, child in project.of(kind).items():
                        if item in ids(child.get('Цель')):
                            print(f'    {key}. {child.get("Название") or child.get(title, "")}'
                                  + (f' [{child["Статус"]}]' if child.get('Статус') else ''))
        if goal not in links_up:
            print('  проектов нет')
    return 0


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('init', help='встроить набор или обновить его')
    p.add_argument('office', type=Path)
    p.add_argument('--project', type=Path, action='append', default=[], help='папка проекта, можно повторять')
    p.add_argument('--all', action='store_true', help='все папки внутри')
    p.add_argument('--apply', action='store_true', help='записать изменения')
    p = sub.add_parser('add', help='подключить проект')
    p.add_argument('office', type=Path)
    p.add_argument('project', type=Path)
    p.add_argument('--apply', action='store_true')
    p = sub.add_parser('check', help='проверить связи')
    p.add_argument('office', type=Path)
    p.add_argument('--today', type=date.fromisoformat, default=date.today())
    p = sub.add_parser('map', help='показать дерево от целей')
    p.add_argument('office', type=Path)
    args = parser.parse_args()
    office = args.office.expanduser().resolve()
    try:
        if args.command == 'check':
            return check(office, args.today)
        if args.command == 'map':
            return show_map(office)
        projects = [args.project] if args.command == 'add' else args.project
        install(office, [p.expanduser() for p in projects], getattr(args, 'all', False), args.apply)
        return 0
    except (Problem, OSError, json.JSONDecodeError) as exc:
        print('Остановлено:', exc, file=sys.stderr)
        return 2


if __name__ == '__main__':
    sys.exit(main())
