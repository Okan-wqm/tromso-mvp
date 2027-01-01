"""The security scan's report (security-harness/scan.sh, the last step): every area's run and coverage, every finding with
its reproduction's result and its verdict, put together without a model.

    python3 report.py WORK_DIR [--language tr|en]

Reads WORK_DIR/areas/<area>.run.json (how the agent's run ended), <area>.json (what it covered), findings/<id>/
finding.json, repro.json and verdict.json; writes report.md (for people), report.sarif (SARIF 2.1.0, for tools such as
GitHub code scanning: the confirmed findings and those a person must judge) and report.json (everything, merged).
Nothing is dropped: a finding whose file does not hold to finding.schema.json is listed as malformed with why, an area
whose run did not end cleanly or left no coverage note is said to be incomplete."""
import json
import sys
from pathlib import Path

SEVERITIES = ('critical', 'high', 'medium', 'low', 'info')
VERDICTS = ('confirmed', 'needs_human', 'not_reproduced', 'false_positive')
REQUIRED = {'id', 'area', 'title', 'severity', 'confidence', 'status', 'locations', 'description', 'impact',
            'reproduction', 'fix', 'repro_script', 'known'}
ENUMS = {'severity': SEVERITIES, 'confidence': ('high', 'medium', 'low'), 'status': ('reproduced', 'code-only'),
         'known': ('new', 'known', 'accepted')}

WORDS = {
    'en': {
        'title': 'Security scan', 'commit': 'Source commit', 'summary': 'Summary', 'areas': 'Areas',
        'area': 'Area', 'run': 'Run', 'cost': 'Cost (USD)', 'covered': 'Covered', 'not_covered': 'Not covered',
        'complete': 'complete', 'incomplete': 'INCOMPLETE', 'no_note': 'the agent left no coverage note',
        'findings': 'Findings', 'none': 'None.', 'severity': 'Severity', 'verdict': 'Verdict', 'repro': 'Reproduction',
        'where': 'Where', 'impact': 'Impact', 'steps': 'Steps', 'fix': 'Fix', 'reason': 'Verdict reason',
        'known': 'Already written down', 'malformed': 'Malformed findings (kept, not judged)',
        'weak': 'Weak points of this scan', 'unverified': 'not judged (no verdict file)',
        'repro_codes': {0: 'reproduced (exit 0)', 1: 'not reproduced (exit 1)', 124: 'timed out'},
        'no_script': 'no script (code-only)', 'not_run': 'not run',
        'verdicts': {'confirmed': 'confirmed', 'needs_human': 'a person must judge', 'not_reproduced': 'not reproduced',
                     'false_positive': 'false positive'},
        'counts': 'Confirmed: {confirmed}; a person must judge: {needs_human}; not reproduced: {not_reproduced}; '
                  'false positive: {false_positive}; not judged: {unjudged}; malformed: {malformed}.',
        'weak_lines': [
            'Only the committed source was read (uncommitted changes were not scanned).',
            'The dependencies are not scanned here: CI\'s security and rust jobs do that (pip-audit, npm audit, '
            'cargo deny).',
            'A model can miss a vulnerability: an empty area is not a proof that none is there.',
            'The target ran the test world\'s synthetic data; a farm\'s own configuration (its proxy, its VPN, '
            'Cloudflare) was not part of it.',
        ],
    },
    'tr': {
        'title': 'Güvenlik taraması', 'commit': 'Taranan commit', 'summary': 'Özet', 'areas': 'Alanlar',
        'area': 'Alan', 'run': 'Çalışma', 'cost': 'Maliyet (USD)', 'covered': 'Bakılanlar',
        'not_covered': 'Bakılmayanlar', 'complete': 'tamamlandı', 'incomplete': 'TAMAMLANMADI',
        'no_note': 'ajan kapsam notu bırakmadı', 'findings': 'Bulgular', 'none': 'Yok.', 'severity': 'Önem',
        'verdict': 'Karar', 'repro': 'Tekrar', 'where': 'Yer', 'impact': 'Etki', 'steps': 'Adımlar',
        'fix': 'Düzeltme', 'reason': 'Kararın gerekçesi', 'known': 'Daha önce yazılmış',
        'malformed': 'Bozuk bulgu dosyaları (saklandı, değerlendirilmedi)', 'weak': 'Bu taramanın zayıf noktaları',
        'unverified': 'değerlendirilmedi (karar dosyası yok)',
        'repro_codes': {0: 'tekrarlandı (çıkış 0)', 1: 'tekrarlanmadı (çıkış 1)', 124: 'zaman aşımı'},
        'no_script': 'betik yok (yalnız kod)', 'not_run': 'çalıştırılmadı',
        'verdicts': {'confirmed': 'doğrulandı', 'needs_human': 'bir insan karar vermeli',
                     'not_reproduced': 'tekrarlanamadı', 'false_positive': 'yanlış alarm'},
        'counts': 'Doğrulanan: {confirmed}; insan kararı gereken: {needs_human}; tekrarlanamayan: {not_reproduced}; '
                  'yanlış alarm: {false_positive}; değerlendirilmeyen: {unjudged}; bozuk: {malformed}.',
        'weak_lines': [
            'Yalnızca commit edilmiş kaynak okundu (commit edilmemiş değişiklikler taranmadı).',
            'Bağımlılıklar burada taranmadı: bunu CI\'daki security ve rust işleri yapıyor (pip-audit, npm audit, '
            'cargo deny).',
            'Bir model açık kaçırabilir: bulgusuz bir alan, orada açık olmadığının kanıtı değildir.',
            'Hedef, test dünyasının sahte verisiyle çalıştı; bir çiftliğin kendi ayarları (proxy, VPN, Cloudflare) '
            'taramanın parçası değildi.',
        ],
    },
}


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8')), None
    except FileNotFoundError:
        return None, 'missing'
    except (ValueError, OSError) as error:
        return None, f'{type(error).__name__}: {error}'


def problems_of(finding, folder):
    """What keeps a finding's file from holding to finding.schema.json (the checks a reader relies on)."""
    if not isinstance(finding, dict):
        return ['not a JSON object']
    found = [f'missing {key}' for key in sorted(REQUIRED - finding.keys())]
    for key, allowed in ENUMS.items():
        if key in finding and finding[key] not in allowed:
            found.append(f'{key} is {finding[key]!r}, not one of {", ".join(allowed)}')
    if finding.get('id') != folder:
        found.append(f'id {finding.get("id")!r} is not its folder\'s name {folder!r}')
    locations = finding.get('locations')
    if not isinstance(locations, list) or not all(isinstance(each, dict) and isinstance(each.get('file'), str)
                                                  and isinstance(each.get('line'), int) for each in locations):
        found.append('locations must be a list of {file, line}')
    return found


def collect(work):
    work = Path(work)
    areas = {}
    for run in sorted((work / 'areas').glob('*.run.json')):
        name = run.name[:-len('.run.json')]
        ended, _ = read_json(run)
        coverage, why = read_json(work / 'areas' / f'{name}.json')
        areas[name] = {'run': ended or {}, 'coverage': coverage, 'coverage_problem': why}
    findings, malformed = [], []
    for path in sorted((work / 'findings').glob('*/finding.json')):
        folder = path.parent.name
        finding, why = read_json(path)
        problems = [why] if why else problems_of(finding, folder)
        if problems:
            malformed.append({'folder': folder, 'problems': problems})
            continue
        repro, _ = read_json(path.parent / 'repro.json')
        verdict, _ = read_json(path.parent / 'verdict.json')
        if verdict is not None and verdict.get('verdict') not in VERDICTS:
            verdict = None
        findings.append({**finding, 'repro_result': repro, 'verdict': verdict})
    order = {name: index for index, name in enumerate(VERDICTS)}
    findings.sort(key=lambda each: (order.get((each['verdict'] or {}).get('verdict'), len(VERDICTS)),
                                    SEVERITIES.index(final_severity(each)), each['id']))
    commit = (work.parent / 'src' / '.scan-commit')
    return {'commit': commit.read_text().strip() if commit.exists() else None, 'areas': areas, 'findings': findings,
            'malformed': malformed}


def final_severity(finding):
    verdict = finding.get('verdict') or {}
    return verdict.get('severity') if verdict.get('severity') in SEVERITIES else finding['severity']


def repro_words(finding, words):
    if not finding.get('repro_script'):
        return words['no_script']
    result = finding.get('repro_result')
    if not result or result.get('exit_status') is None:
        return words['not_run']
    status = result['exit_status']
    return words['repro_codes'].get(status, f'exit {status}')


def area_complete(area):
    return bool(area['run'].get('complete')) and area['coverage'] is not None


def markdown(merged, language):
    words = WORDS.get(language, WORDS['en'])
    lines = [f'# {words["title"]}', '']
    if merged['commit']:
        lines += [f'{words["commit"]}: `{merged["commit"]}`', '']
    counts = {name: 0 for name in VERDICTS}
    unjudged = 0
    for finding in merged['findings']:
        verdict = (finding['verdict'] or {}).get('verdict')
        if verdict in counts:
            counts[verdict] += 1
        else:
            unjudged += 1
    lines += [f'## {words["summary"]}', '',
              words['counts'].format(**counts, unjudged=unjudged, malformed=len(merged['malformed'])), '']
    lines += [f'## {words["areas"]}', '', f'| {words["area"]} | {words["run"]} | {words["cost"]} |', '|---|---|---|']
    total = 0.0
    for name, area in merged['areas'].items():
        cost = area['run'].get('cost_usd') or 0
        total += cost
        state = words['complete'] if area_complete(area) else words['incomplete']
        detail = area['run'].get('ended_as') or ''
        if area['coverage'] is None:
            detail = f'{detail}; {words["no_note"]}'.strip('; ')
        lines.append(f'| {name} | {state} ({detail}) | {cost:.2f} |')
    lines += [f'| | | **{total:.2f}** |', '']
    for name, area in merged['areas'].items():
        coverage = area['coverage'] or {}
        if not coverage:
            continue
        lines += [f'### {name}', '']
        for key in ('covered', 'not_covered'):
            entries = coverage.get(key) or []
            if entries:
                lines += [f'**{words[key]}:**', ''] + [f'- {entry}' for entry in entries] + ['']
        if coverage.get('notes'):
            lines += [str(coverage['notes']), '']
    lines += [f'## {words["findings"]}', '']
    if not merged['findings']:
        lines += [words['none'], '']
    for finding in merged['findings']:
        verdict = finding['verdict'] or {}
        said = words['verdicts'].get(verdict.get('verdict'), words['unverified'])
        lines += [f'### {finding["id"]}: {finding["title"]}', '',
                  f'- {words["severity"]}: **{final_severity(finding)}** ({finding["confidence"]}), '
                  f'{finding.get("cwe") or "-"}',
                  f'- {words["verdict"]}: **{said}**',
                  f'- {words["repro"]}: {repro_words(finding, words)}',
                  f'- {words["where"]}: ' + ', '.join(f'`{each["file"]}:{each["line"]}`' for each in finding['locations'])]
        if finding['known'] != 'new':
            lines.append(f'- {words["known"]}: {finding["known"]} ({finding.get("known_where") or "-"})')
        lines += ['', finding['description'], '', f'**{words["impact"]}:** {finding["impact"]}', '',
                  f'**{words["steps"]}:** {finding["reproduction"]}', '', f'**{words["fix"]}:** {finding["fix"]}', '']
        if verdict.get('reason'):
            lines += [f'**{words["reason"]}:** {verdict["reason"]}', '']
    if merged['malformed']:
        lines += [f'## {words["malformed"]}', '']
        lines += [f'- `{each["folder"]}`: {"; ".join(each["problems"])}' for each in merged['malformed']] + ['']
    lines += [f'## {words["weak"]}', ''] + [f'- {line}' for line in words['weak_lines']]
    incomplete = [name for name, area in merged['areas'].items() if not area_complete(area)]
    if incomplete:
        lines.append(f'- {words["incomplete"]}: {", ".join(incomplete)}')
    return '\n'.join(lines) + '\n'


def sarif(merged):
    """SARIF 2.1.0: the confirmed findings and those a person must judge; a rule per CWE (or per area without one)."""
    level = {'critical': 'error', 'high': 'error', 'medium': 'warning', 'low': 'note', 'info': 'note'}
    rules, results = {}, []
    for finding in merged['findings']:
        verdict = (finding['verdict'] or {}).get('verdict')
        if verdict not in ('confirmed', 'needs_human'):
            continue
        rule = finding.get('cwe') or f'farm-scan/{finding["area"]}'
        rules.setdefault(rule, {'id': rule, 'shortDescription': {'text': rule}})
        results.append({
            'ruleId': rule,
            'level': level[final_severity(finding)],
            'message': {'text': f'{finding["title"]}\n\n{finding["description"]}'},
            'locations': [{'physicalLocation': {'artifactLocation': {'uri': each['file']},
                                                'region': {'startLine': each['line']}}}
                          for each in finding['locations']],
            'partialFingerprints': {'farmScanId': finding['id']},
            'properties': {'verdict': verdict, 'severity': final_severity(finding), 'area': finding['area']},
        })
    return {'$schema': 'https://json.schemastore.org/sarif-2.1.0.json', 'version': '2.1.0',
            'runs': [{'tool': {'driver': {'name': 'farm-security-scan', 'rules': list(rules.values())}},
                      'results': results}]}


def main(argv):
    if not argv or argv[0].startswith('-'):
        print(__doc__)
        return 2
    work = Path(argv[0])
    language = argv[argv.index('--language') + 1] if '--language' in argv else 'tr'
    merged = collect(work)
    (work / 'report.json').write_text(json.dumps(merged, indent=2, ensure_ascii=False), encoding='utf-8')
    (work / 'report.md').write_text(markdown(merged, language), encoding='utf-8')
    (work / 'report.sarif').write_text(json.dumps(sarif(merged), indent=2, ensure_ascii=False), encoding='utf-8')
    print(f'{len(merged["findings"])} findings, {len(merged["malformed"])} malformed, {len(merged["areas"])} areas: '
          f'{work / "report.md"}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
