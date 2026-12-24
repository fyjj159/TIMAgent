"""Recompute explicit formulation quantities without completing ambiguous recipes."""
import re
from decimal import Decimal
from math import fsum, isfinite
from unicodedata import normalize

NUMBER = r'\d+(?:\.\d+)?'
TABLE = re.compile(r'(?m)(?:^[ \t]*\|[^\n]*\|[ \t]*(?:\n|$)){3,}')
GRAM = r'(?:\(\s*g\s*\)|/\s*g$|\bgrams?\b|克)'
DENSITY = r'(?P<unit>(?:kg\s*/\s*m|g\s*/\s*cm)\s*\^?3)'
BULK_DENSITY = re.compile(r'堆积|松装|振实|填充|\b(?:packing|bulk|tap(?:ped)?)\b', re.I)
MATRIX = re.compile(r'基体|硅油|树脂|pdms|silicone oil|\b(matrix|binder|resin)\b', re.I)
FILLER = re.compile(r'填料|氧化铝|氮化铝|氮化硼|(?<![a-z0-9])(?:al2o3|aln|(?:h-)?bn|alumina|filler)(?![a-z0-9])', re.I)
ADDITIVE = re.compile(r'助剂|偶联剂|抗沉降剂|分散剂|\b(additive|coupling agent)\b', re.I)
TOTAL = re.compile(r'^(?:体系|配方|预混料|成品)?(?:合计|总计|总量)$|^(?:batch |mixture |grand )?total$', re.I)
FILLER_SUBTOTAL = re.compile(r'^(?:填料(?:合计|总计|总量|小计)|(?:total filler|filler subtotal))$', re.I)
PREMIX = r'预混料|预混物|premix'
EXTRA = re.compile(rf'(?:额外添加剂|添加剂|additives)[^。\n]{{0,28}}(?:单列|另计|单独|不计入|不含|excluded)|'
                   rf'(?:不计入|不含|不包括|excluding)[^。\n]{{0,22}}(?:{PREMIX}|添加剂|additives)|额外添加剂', re.I)
BATCH = re.compile(rf'({NUMBER})\s*g\s*[^。\n;]{{0,30}}?(?:{PREMIX}|成品|总质量|总批量|total batch)', re.I)
FILLER_VOL = re.compile(r'(?:总)?填料\s*(?:总)?(?:体积(?:分数|占比)|占总体积|占比)|'
                        r'(?:总)?体积分数|\b(?:total )?filler volume (?:fraction|loading)\b', re.I)
VOL_VALUE = re.compile(rf'(?<![\d.\-–~至/])({NUMBER})\s*vol\s*%', re.I)
LOADING_SUFFIX = re.compile(r'^\s*(?:填充量|填充率|填充水平|(?:的\s*)?(?:球形|片状|颗粒)?\s*'
                            + FILLER.pattern + r')', re.I)
NON_CURRENT = re.compile(r'目标(?:体积|为)|目标值|设计目标|若计入|计入添加剂|成品体积|待重算|文献报道|'
                         r'原先|此前|\b(?:target|literature|previously)\b', re.I)


def _clean(value):
    return normalize('NFKC', value).replace('*', '').replace('`', '').strip()


def _number(value, *, percent=False):
    suffix = r'\s*(?:(?:wt|vol)\s*)?%' if percent else r'(?:\s*g)?'
    hit = re.fullmatch(rf'({NUMBER}){suffix}', value, re.I)
    if percent and not hit:  # the table header can supply the percent unit
        hit = re.fullmatch(rf'({NUMBER})', value)
    return Decimal(hit[1]) if hit else None


def _matches(claimed, actual):
    return abs(claimed - Decimal(str(actual))) <= Decimal('0.5').scaleb(claimed.as_tuple().exponent) + Decimal('1e-9')


def _column(headers, pattern, unit=''):
    return next((i for i, header in enumerate(headers)
                 if re.search(pattern, header, re.I) and re.search(unit, header, re.I)), None)


def _formulation(text):
    candidates = []
    for block in TABLE.finditer(text):
        lines = block[0].splitlines()
        rows = [[_clean(x) for x in line.strip().strip('|').split('|')] for line in lines]
        headers = rows[0]
        material_col = _column(headers, r'^(?:组分|材料(?:名称)?|成分|ingredient|component|material)$')
        mass_col = _column(headers, r'质量|称量|mass|weigh', GRAM)
        if material_col is None or mass_col is None or len(rows) < 4:
            continue
        if any(not re.fullmatch(r':?-{2,}:?', x) for x in rows[1]) or any(len(row) != len(headers) for row in rows[1:]):
            continue
        candidates.append((lines[2:], rows[2:], headers, material_col, mass_col))
    return candidates[0] if len(candidates) == 1 else None


def _density(text, name, row, density_col, density_unit):
    if density_col is not None:
        value = _number(row[density_col]) if density_unit else None
        return _in_g_cm3(value, density_unit)
    # Also accept an explicit density list outside the table, using an alias
    # printed in the component name.
    aliases = [name.split('(')[0].strip(), *re.findall(r'\(([A-Za-z][A-Za-z0-9 -]+)\)', name)]
    if name.endswith('硅油'):
        aliases.append('硅油')
    values = set()
    for alias in aliases:
        for match in re.finditer(rf'(?<![A-Za-z0-9]){re.escape(alias)}(?![A-Za-z0-9])\s*'
                                 rf'(?:密度\s*)?(?:为|[:=])?\s*({NUMBER})\s*{DENSITY}', text, re.I):
            values.add(_in_g_cm3(Decimal(match[1]), match['unit']))
    return next(iter(values)) if len(values) == 1 else None


def _in_g_cm3(value, unit):
    if value is None or value <= 0:
        return None
    return float(value / 1000 if unit.lower().startswith('kg') else value)


def _reference_densities(ingredients, execute):
    """Consult exact tool aliases only; retain every lookup's receipt reference."""
    refs, values, looked_up = {}, {}, set()
    if len(ingredients) > 12:  # same bound as calculate_volume_fractions
        return refs, values
    for item in ingredients:
        if not item['mass_g'] or item['density_g_cm3'] is not None:
            continue
        name = item['material']
        if name not in looked_up:
            looked_up.add(name)
            receipt = execute('lookup_material', dict(material=name))
            if receipt:
                refs[name] = receipt['ref']
                result = receipt.get('result')
                if (isinstance(result, dict) and result.get('status') == 'FOUND'
                        and result.get('origin') and result.get('scope')
                        and isinstance(result.get('properties'), dict)):
                    raw = result['properties'].get('density_gcm3')
                    value = _number(str(raw))
                    if value is not None and value > 0 and isfinite(float(value)):
                        values[name] = dict(value_g_cm3=float(value), origin=result['origin'], scope=result['scope'],
                                            receipt=receipt['ref'])
        if name in values:
            item['density_g_cm3'] = values[name]['value_g_cm3']
    return refs, values


def _volume_claims(text, total_line):
    claims = []
    for line in text.splitlines():
        if line.startswith('|') and line != total_line:
            continue
        for section in re.split(r'[。；;，,]', line):
            normalized = _clean(section)
            if NON_CURRENT.search(normalized):
                continue
            label = FILLER_VOL.search(normalized)
            tail = normalized[label.end():] if label else normalized
            hits = list(VOL_VALUE.finditer(tail))
            if len(hits) != 1 or re.search(rf'{NUMBER}\s*[-–~至]\s*{NUMBER}', tail):
                continue
            suffix = tail[hits[0].end():]
            # Recognize declarative loading references as well as the main
            # equation. Exclude model scenarios such as “在 30 vol% 时”.
            if label or LOADING_SUFFIX.match(suffix):
                claims.append((Decimal(hits[0][1]), section.strip()))
    return claims


def audit_formulation(text, query, execute):
    """Return bounded checks and D4 feedback from real, locally executed tools."""
    checks, issues = {}, []
    table = _formulation(text)

    def unknown(field, reason, **details):
        checks[field] = dict(status='UNKNOWN', reason=reason, **details)

    def compare(field, section, claims, computed, unit, receipt, suggestion, *, references=None):
        # Claims are (printed number, exact original excerpt, expected number).
        conflicts = [(x, quote, value) for x, quote, value in claims if not _matches(x, value)]
        checks[field] = report = dict(
            status='ESTIMATE' if references else 'MISMATCH' if conflicts else 'MATCH' if claims else 'UNKNOWN', unit=unit,
            recomputed=computed, receipt=receipt['ref'] if receipt else None,
            claims=[dict(value=float(x), quote=quote, expected=value) for x, quote, value in claims],
        )
        if references:
            report.update(reason='generic_constituent_density_not_grade_or_packing_measurement', density_references=references)
        elif not claims:
            report['reason'] = 'no_explicit_comparable_claim'
        if conflicts and not references:
            original, quote, expected = conflicts[0]
            observation = dict(report, claimed=float(original), expected=expected)
            details = '；'.join(f'{x} → {value:.4f} {unit}' for x, _, value in conflicts[:6])
            issues.append(dict(audit_code=field, dimension='D4', section=section, kind='calculation', quote=quote,
                description=f'按正文逐项输入复算，原值与计算值不一致（{details}）。', suggestion=suggestion,
                observed=observation, related_quotes=list(dict.fromkeys(q for _, q, _ in conflicts))))

    if table is None:
        unknown('filler_volume', 'no_unique_explicit_gram_table')
        return checks, issues

    lines, rows, headers, ingredient_col, mass_col = table
    wt_col = _column(headers, r'质量(?:分数|百分比)|\bmass (?:fraction|percent)|\bwt\s*%', r'%|百分比')
    vol_col = _column(headers, r'体积(?:分数|百分比)|\bvolume (?:fraction|percent)|\bvol\s*%', r'%|百分比')
    density_col = _column(headers, r'密度|density')
    unit_match = (re.search(DENSITY, headers[density_col], re.I)
                  if density_col is not None and not BULK_DENSITY.search(headers[density_col]) else None)
    volume_col = _column(headers, r'^体积\s*\(|^volume\s*\(', r'cm\s*\^?3')
    content = _clean(text)
    premix = bool(re.search(PREMIX, query, re.I) and EXTRA.search(query + '\n' + text))
    basis = '基体与填料预混料（额外添加剂不计入）' if premix else '表中列出的全部组分'
    ingredients, fillers, formulation = [], [], []
    total_row = filler_subtotal = None
    for line, row in zip(lines, rows):
        name = row[ingredient_col]
        if TOTAL.fullmatch(name):
            if total_row is not None:
                unknown('filler_volume', 'ambiguous_total_rows')
                return checks, issues
            total_row = (line.strip(), row)
            continue
        if FILLER_SUBTOTAL.fullmatch(name):
            if filler_subtotal is not None:
                unknown('filler_volume', 'ambiguous_filler_subtotals')
                return checks, issues
            filler_subtotal = (line.strip(), row)
            continue
        mass = _number(row[mass_col])
        if not name or mass is None:
            unknown('mass_total', 'unclear_mass_or_additive_basis', quote=line.strip())
            unknown('filler_volume', 'unclear_mass_or_additive_basis')
            return checks, issues
        role = 'matrix' if MATRIX.search(name) else 'additive' if ADDITIVE.search(name) else (
            'filler' if FILLER.search(name) or any(re.match(r'^(?:主导热|粗|细)?填料', cell) for cell in row)
            else 'unknown')
        density = _density(content, name, row, density_col, unit_match['unit'] if unit_match else None)
        ingredients.append(dict(material=name, mass_g=float(mass), density_g_cm3=density))
        fillers.append(role)
        formulation.append((line.strip(), row))
    total = fsum(x['mass_g'] for x in ingredients)
    if not total:
        unknown('filler_volume', 'nonpositive_or_missing_mass')
        return checks, issues
    total_line, summary = total_row or ('', [''] * len(headers))
    target = BATCH.search(_clean(query))
    if premix and any(role == 'additive' and row['mass_g'] for role, row in zip(fillers, ingredients)):
        non_additive_mass = fsum(row['mass_g'] for role, row in zip(fillers, ingredients) if role != 'additive')
        if target and any(role == 'unknown' for role in fillers):
            unknown('mass_total', 'unclear_mass_or_additive_basis')
        elif target and non_additive_mass != total and _matches(Decimal(target[1]), total):
            additive_quote = next(line for role, (line, _) in zip(fillers, formulation) if role == 'additive')
            compare('mass_total', 'mass_ratio', [(Decimal(target[1]), additive_quote, non_additive_mass)],
                    non_additive_mass, 'g', None, '这项添加剂应单列；重新核对不含添加剂的预混料质量。')
        else:
            unknown('mass_total', 'table_mixes_premix_and_added_components')
        unknown('filler_volume', 'table_mixes_premix_and_added_components')
        return checks, issues
    masses = [(value, total_line, total)] if (value := _number(summary[mass_col])) is not None else []
    if target and (not re.search(PREMIX, query, re.I) or premix):
        masses.append((Decimal(target[1]), formulation[0][0], total))
    compare('mass_total', 'mass_ratio', masses, total, 'g', None,
            '统一质量基准、逐项称量和合计；若为预混料，额外添加剂须单列。')
    if premix:
        unknown('finished_volume', 'extra_additives_not_in_premix_basis')

    if wt_col is not None:
        wts = [_number(row[wt_col], percent=True) for _, row in formulation]
        claims = [(value, line, 100 * ing['mass_g'] / total)
                  for value, (line, _), ing in zip(wts, formulation, ingredients) if value is not None]
        if (stated := _number(summary[wt_col], percent=True)) is not None:
            explicit_sum = float(sum(wts)) if all(x is not None for x in wts) else 100.0
            claims.append((stated, total_line, explicit_sum))
        batch = None
        if target and all(x is not None for x in wts) and sum(wts) == 100:
            labels = [f"{i + 1}. {row['material']}" for i, row in enumerate(ingredients)]
            batch = execute('calculate_batch', dict(total_mass_g=float(target[1]), basis=basis,
                            mass_percent=dict(zip(labels, map(float, wts)))))
        compare('batch_wt', 'mass_ratio', claims, [x[2] for x in claims], 'wt%', batch,
                '统一预混料或成品分母，核对同一基准的 wt%、逐项称量及添加剂。')
        if batch and isinstance(batch['result'], dict) and batch['result'].get('status') == 'CALCULATED':
            expected_masses = batch['result']['ingredient_mass_g']
            batch_claims = [(_number(row[mass_col]), line, expected_masses[key])
                            for key, (line, row) in zip(labels, formulation)]
            compare('batch_grams', 'mass_ratio', batch_claims, expected_masses, 'g', batch,
                    '按同一批量和质量百分比核对每项称量，修订后复核体积分数。')

    lookup_refs, reference_values = _reference_densities(ingredients, execute)
    receipt = execute('calculate_volume_fractions', dict(ingredients=ingredients, basis=basis))
    result = receipt['result'] if receipt else {}
    if not isinstance(result, dict) or result.get('status') != 'CALCULATED':
        unknown('filler_volume', 'calculation_inputs_missing_or_tool_unavailable',
                missing_density=[row['material'] for row in ingredients if row['mass_g'] and not row['density_g_cm3']],
                receipt=receipt['ref'] if receipt else None)
        if lookup_refs:
            checks['filler_volume'].update(density_lookup_refs=lookup_refs, density_references=reference_values)
        return checks, issues

    calculated = result['ingredients']
    all_volume = fsum(x['volume_cm3'] for x in calculated)
    distribute = []
    if vol_col is not None:
        distribute = [(x, line, component['volume_percent']) for (line, row), component in zip(formulation, calculated)
                      if (x := _number(row[vol_col], percent=True)) is not None]
        if (x := _number(summary[vol_col], percent=True)) is not None:
            distribute.append((x, total_line, 100.0))
    compare('volume_distribution', 'volume_fraction', distribute,
            [row['volume_percent'] for row in calculated], 'vol%', receipt,
            '同步复算组分及合计 vol%，用同一总体积作分母，勿将归一化差额写成孔隙。', references=reference_values)
    if volume_col is not None:
        volume_rows = [(x, line, component['volume_cm3']) for (line, row), component in zip(formulation, calculated)
                       if (x := _number(row[volume_col])) is not None]
        if (x := _number(summary[volume_col])) is not None:
            # A sum of correctly rounded row entries is also a valid display.
            expected_total = all_volume
            if len(volume_rows) == len(calculated) and all(_matches(value, expected)
                        for value, _, expected in volume_rows):
                displayed_total = sum(value for value, _, _ in volume_rows)
                if _matches(x, displayed_total):
                    expected_total = float(displayed_total)
            volume_rows.append((x, total_line, expected_total))
        compare('component_volume', 'volume_fraction', volume_rows, all_volume, 'cm³', receipt,
                '逐行复算 m/ρ 和总体积；使用实际组分、密度单位及相同计量基准。', references=reference_values)

    if 'filler' not in fillers or 'matrix' not in fillers or 'unknown' in fillers:
        unknown('filler_volume', 'constituent_roles_ambiguous', receipt=receipt['ref'])
        if lookup_refs:
            checks['filler_volume'].update(density_lookup_refs=lookup_refs, density_references=reference_values)
        return checks, issues
    value = fsum(x['volume_percent'] for x, role in zip(calculated, fillers) if role == 'filler')
    claims = [(x, quote, value) for x, quote in _volume_claims(text, total_line)]
    if filler_subtotal and vol_col is not None:
        quote, row = filler_subtotal
        if (printed := _number(row[vol_col], percent=True)) is not None:
            claims.insert(0, (printed, quote, value))
    compare('filler_volume', 'volume_fraction', claims, value, 'vol%', receipt,
            '按相同质量基准同步修订各处体积分数、表内组分与总量；复核填充/级配或取向、'
            '堆积与黏度、加工可行性及热导推论。缺少验证的性能仍保留未知。', references=reference_values)
    checks['filler_volume'].update(basis=basis, assumptions=result['assumption'], inputs=ingredients)
    if lookup_refs:
        checks['filler_volume']['density_lookup_refs'] = lookup_refs
    for issue in issues:
        if issue['audit_code'] == 'filler_volume':
            issue['observed'].update(basis=basis, assumptions=result['assumption'], inputs=ingredients)
    return checks, issues
