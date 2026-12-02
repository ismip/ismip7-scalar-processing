"""Tests for the ensemble driver's planning logic.

The driver's job is to decide, for each directory under a submissions root,
whether it is a processable unit and which historical run it pairs with.  Those
decisions are what these tests pin; actually running the units is covered by
the integration tests.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest

from ismip7_scalars.ensemble import (
    SELF_PAIRED_SCENARIOS,
    build_command,
    build_parser,
    discover_units,
    format_report,
    hist_configid_for,
    keep_unit,
    load_core_csv,
    load_hist_links,
    main,
    unit_status,
)

CORE = {
    'C001': {'scenario': 'historical', 'esm': 'CESM-WACCM'},
    'C002': {'scenario': 'historical', 'esm': 'MRI-ESM2-0'},
    'C003': {'scenario': 'ssp370', 'esm': 'CESM-WACCM'},
    'C004': {'scenario': 'ssp370', 'esm': 'MRI-ESM2-0'},
    'C009': {'scenario': 'ctrl', 'esm': 'CESM-WACCM'},
    'C010': {'scenario': 'ctrl', 'esm': 'MRI-ESM2-0'},
    'C011': {'scenario': 'ocx', 'esm': '-'},
}


def make_args(modelpath, **overrides):
    args = dict(region='AIS', modelpath=modelpath, datapath=None,
                params_path=None, outpath=None, exp_group=None, groups=None,
                models=None, configids=None, histout=None, basins=False,
                base_variants=False, csv=None, netcdf=None, python='python',
                hist_links=None)
    args.update(overrides)
    return SimpleNamespace(**args)


def make_unit(root, group='ISMIP7', model='SYNTH1', exp_group='CORE',
              configid='C003', var='lithk', esm='CESM2-WACCM',
              experiment='ssp370', region='AIS', years='2015-2100',
              fname=None):
    """Create one unit directory holding a single model file."""
    path = os.path.join(root, group, model, exp_group, configid)
    os.makedirs(path, exist_ok=True)
    if fname is None:
        fname = (f'{var}_{region}_{group}_{model}_m001_{esm}_f001'
                 f'_{experiment}_{configid}_{years}.nc')
    open(os.path.join(path, fname), 'wb').close()
    return (group, model, exp_group, configid, path)


class TestLoadCoreCsv:
    def test_bundled_table_is_readable(self):
        """The CORE table ships as package data, not as a repo-relative path."""
        core = load_core_csv()
        assert core['C001']['scenario'] == 'historical'
        assert 'CESM' in core['C001']['esm']

    def test_bundled_table_pairs_every_esm_driven_projection(self):
        core = load_core_csv()
        for cid, row in core.items():
            if row['scenario'] in SELF_PAIRED_SCENARIOS:
                continue
            if row['esm'] in ('', '-'):
                continue  # no forcing ESM, so no historical run to pair with
            hcid = hist_configid_for(cid, core)
            assert hcid is not None, cid
            assert core[hcid]['scenario'] == 'historical'

    def test_experiment_without_a_forcing_esm_has_no_pair(self):
        """``ocx`` (C011) has no ESM column, so the table gives no pair.

        The driver handles C011 as a self-paired scenario instead of asking
        this rule, which must never hand a configid back to itself.
        """
        core = load_core_csv()
        assert core['C011']['esm'] == '-'
        assert hist_configid_for('C011', core) is None

    def test_missing_file_returns_empty(self, tmp_path, capsys):
        assert load_core_csv(str(tmp_path / 'nope.csv')) == {}
        assert 'WARNING' in capsys.readouterr().out


class TestLoadHistLinks:
    def test_row_links_the_projection_group(self, tmp_path):
        path = tmp_path / 'links.csv'
        path.write_text('group,model,configid,hist_configid\n'
                        'ISMIP7,SYNTH1,P007,P001\n')
        assert load_hist_links(str(path)) == {
            ('ISMIP7', 'SYNTH1', 'P007'): ('P001', None)}

    def test_explicit_hist_exp_group_column_is_kept(self, tmp_path):
        path = tmp_path / 'links.csv'
        path.write_text('group,model,configid,hist_configid,hist_exp_group\n'
                        'ISMIP7,SYNTH1,E005,C001,CORE\n')
        assert load_hist_links(str(path)) == {
            ('ISMIP7', 'SYNTH1', 'E005'): ('C001', 'CORE')}

    def test_the_same_configid_under_two_models_is_two_keys(self, tmp_path):
        """PPE numbering is per model, so P007 pairs differently in each."""
        path = tmp_path / 'links.csv'
        path.write_text('group,model,configid,hist_configid\n'
                        'GroupA,ModelA,P007,P001\n'
                        'GroupB,ModelB,P007,P003\n')
        links = load_hist_links(str(path))
        assert links[('GroupA', 'ModelA', 'P007')] == ('P001', None)
        assert links[('GroupB', 'ModelB', 'P007')] == ('P003', None)

    def test_malformed_row_is_skipped_with_a_warning(self, tmp_path, capsys):
        path = tmp_path / 'links.csv'
        path.write_text('group,model,configid,hist_configid\n'
                        'ISMIP7,SYNTH1,P007\n'
                        'ISMIP7,SYNTH1,E005,C001\n')
        assert load_hist_links(str(path)) == {
            ('ISMIP7', 'SYNTH1', 'E005'): ('C001', None)}
        assert 'malformed' in capsys.readouterr().out

    def test_a_row_without_group_or_model_is_malformed(self, tmp_path,
                                                      capsys):
        """The old configid-only schema is refused, not half-read."""
        path = tmp_path / 'links.csv'
        path.write_text('configid,hist_configid\nP007,P001\n')
        assert load_hist_links(str(path)) == {}
        assert 'malformed' in capsys.readouterr().out

    def test_a_repeated_key_warns_and_keeps_the_last_row(self, tmp_path,
                                                        capsys):
        path = tmp_path / 'links.csv'
        path.write_text('group,model,configid,hist_configid\n'
                        'ISMIP7,SYNTH1,P007,P001\n'
                        'ISMIP7,SYNTH1,P007,P005\n')
        links = load_hist_links(str(path))
        assert links == {('ISMIP7', 'SYNTH1', 'P007'): ('P005', None)}
        out = capsys.readouterr().out
        assert 'listed twice' in out
        assert 'P005' in out and 'P001' in out

    def test_missing_file_returns_empty(self, tmp_path):
        assert load_hist_links(str(tmp_path / 'nope.csv')) == {}

    def test_bom_and_crlf_are_tolerated(self, tmp_path):
        """The bundled CORE table ships with a BOM; links files may too."""
        path = tmp_path / 'links.csv'
        path.write_bytes(
            '﻿group,model,configid,hist_configid\r\n'
            'ISMIP7,SYNTH1,P007,P001\r\n'.encode('utf-8'))
        assert load_hist_links(str(path)) == {
            ('ISMIP7', 'SYNTH1', 'P007'): ('P001', None)}


class TestHistConfigidFor:
    def test_cesm_projection_pairs_with_c001(self):
        assert hist_configid_for('C003', CORE) == 'C001'

    def test_mri_projection_pairs_with_c002(self):
        assert hist_configid_for('C004', CORE) == 'C002'

    def test_even_configid_outside_the_table_has_no_pair(self):
        """An ESM/PPE configid's number carries no hist/projection order.

        The parity fallback used to pair an even configid with the odd one
        below it, which guesses a historical run the numbering does not
        define. ESM/PPE projections must be declared with --hist-links
        instead.
        """
        assert hist_configid_for('E004', CORE) is None

    def test_odd_configid_outside_the_table_has_no_pair(self):
        """It must not pair a projection with itself.

        The parity rule used to return the configid unchanged for an odd
        number, which made a projection its own historical reference: every
        SLC series would then be measured against its own last timestep.
        """
        assert hist_configid_for('E003', CORE) is None

    def test_unparseable_configid_has_no_pair(self):
        assert hist_configid_for('Cabc', CORE) is None


class TestDiscoverUnits:
    def test_finds_well_formed_units(self, tmp_path):
        make_unit(str(tmp_path), configid='C001')
        make_unit(str(tmp_path), configid='C003')
        units, skips = discover_units(str(tmp_path))
        assert sorted(u[3] for u in units) == ['C001', 'C003']
        assert skips == []

    @pytest.mark.parametrize('exp_group,configid', [
        ('old_CORE', 'C001'),
        ('CORE_old', 'C001'),
        ('CORE', 'C1'),
        ('CORE', 'X001'),
        ('SCENARIO', 'C001'),
    ])
    def test_non_standard_directories_are_skipped(self, tmp_path, exp_group,
                                                  configid):
        make_unit(str(tmp_path), exp_group=exp_group, configid=configid)
        units, skips = discover_units(str(tmp_path))
        assert units == []
        assert len(skips) == 1
        assert 'non-standard' in skips[0][1]

    def test_hidden_directories_are_invisible(self, tmp_path):
        """A `.snapshot` beside a real unit is neither processed nor reported."""
        make_unit(str(tmp_path), group='.snapshot', exp_group='CORE',
                  configid='C001')
        assert discover_units(str(tmp_path)) == ([], [])

    def test_files_at_unit_depth_are_ignored(self, tmp_path):
        path = os.path.join(str(tmp_path), 'g', 'm', 'CORE')
        os.makedirs(path)
        open(os.path.join(path, 'stray.txt'), 'wb').close()
        units, skips = discover_units(str(tmp_path))
        assert units == [] and skips == []

    def test_empty_root(self, tmp_path):
        assert discover_units(str(tmp_path)) == ([], [])


class TestBuildCommand:
    def test_projection_pairs_with_its_historical(self, tmp_path):
        root = str(tmp_path)
        make_unit(root, configid='C001', experiment='historical',
                  years='1850-2014')
        unit = make_unit(root, configid='C003', experiment='ssp370')
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is not None
        assert cmd[cmd.index('--hist-configid') + 1] == 'C001'
        assert cmd[cmd.index('--hist') + 1] == 'historical'
        assert cmd[cmd.index('--experiment') + 1] == 'ssp370'
        assert 'hist C001' in note

    def test_historical_is_self_paired(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', experiment='historical',
                         years='1850-2014')
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd[cmd.index('--hist-configid') + 1] == 'C001'
        assert 'self-paired' in note

    def test_ocx_is_self_paired(self, tmp_path):
        """ocx (C011) has no historical run: it is its own reference. The
        2015 reference year is defaulted inside scalars, not on this command."""
        root = str(tmp_path)
        unit = make_unit(root, configid='C011', experiment='ocx',
                         esm='ERA5', years='1958-2025')
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is not None
        assert cmd[cmd.index('--hist-configid') + 1] == 'C011'
        assert cmd[cmd.index('--hist') + 1] == 'ocx'
        assert '--refyear' not in cmd
        assert 'self-paired' in note

    def test_ctrl_pairs_with_its_historical(self, tmp_path):
        """ctrl (C009) is a projection: it pairs with C001, not with itself."""
        root = str(tmp_path)
        make_unit(root, configid='C001', experiment='historical',
                  years='1850-2014')
        unit = make_unit(root, configid='C009', experiment='ctrl',
                         years='2015-2300')
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is not None
        assert cmd[cmd.index('--hist-configid') + 1] == 'C001'
        assert cmd[cmd.index('--hist') + 1] == 'historical'
        assert 'hist C001' in note
        assert 'self-paired' not in note

    def test_invokes_the_installed_module(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', experiment='historical')
        cmd, _ = build_command(make_args(root), unit, CORE, {})
        assert cmd[1:3] == ['-m', 'ismip7_scalars']

    def test_missing_historical_is_skipped(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, configid='C003', experiment='ssp370')
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is None
        assert 'no historical C001' in note

    def test_self_pairing_projection_is_refused(self, tmp_path):
        """An ESM projection with no known historical must not pair with
        itself."""
        root = str(tmp_path)
        unit = make_unit(root, exp_group='ESM', configid='E003',
                         experiment='ssp585')
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is None
        assert 'E003' in note

    def test_no_lithk_is_skipped(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', var='topg',
                         experiment='historical')
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is None and note == 'no lithk file'

    def test_non_strict_filename_is_skipped(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', fname='lithk_AIS_junk.nc')
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is None and 'non-strict filename' in note

    def test_filename_configid_must_match_the_directory(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', experiment='historical')
        # A file for C005 sitting in the C001 directory.
        os.rename(
            os.path.join(unit[4], os.listdir(unit[4])[0]),
            os.path.join(unit[4],
                         'lithk_AIS_ISMIP7_SYNTH1_m001_CESM2-WACCM_f001'
                         '_historical_C005_1850-2014.nc'))
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is None and 'non-strict filename' in note

    def test_filename_group_must_match_the_directory(self, tmp_path):
        root = str(tmp_path)
        path = os.path.join(root, 'ISMIP7', 'SYNTH1', 'CORE', 'C001')
        os.makedirs(path)
        open(os.path.join(path,
                          'lithk_AIS_OTHER_SYNTH1_m001_CESM2-WACCM_f001'
                          '_historical_C001_1850-2014.nc'), 'wb').close()
        unit = ('ISMIP7', 'SYNTH1', 'CORE', 'C001', path)
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is None and 'group/model field' in note

    def test_wrong_region_is_skipped(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', region='GrIS',
                         experiment='historical')
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is None and 'non-strict filename' in note

    @pytest.mark.parametrize('option,value,flag', [
        ('params_path', '/params', '--params-path'),
        ('datapath', '/data', '--datapath'),
        ('outpath', '/out', '--outpath'),
    ])
    def test_paths_are_passed_through(self, tmp_path, option, value, flag):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', experiment='historical')
        args = make_args(root, **{option: value})
        cmd, _ = build_command(args, unit, CORE, {})
        assert cmd[cmd.index(flag) + 1] == value

    def test_histout_zero_is_passed_through(self, tmp_path):
        """0 is a meaningful value, so it must not be treated as unset."""
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', experiment='historical')
        cmd, _ = build_command(make_args(root, histout=0), unit, CORE, {})
        assert cmd[cmd.index('--histout') + 1] == '0'

    def test_basins_flag_is_passed_through(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', experiment='historical')
        cmd, _ = build_command(make_args(root, basins=True), unit, CORE, {})
        assert '--basins' in cmd

    def test_base_variants_flag_is_passed_through(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', experiment='historical')
        cmd, _ = build_command(make_args(root), unit, CORE, {})
        assert '--base-variants' not in cmd
        cmd, _ = build_command(make_args(root, base_variants=True), unit,
                               CORE, {})
        assert '--base-variants' in cmd

    @pytest.mark.parametrize('option,value,flag', [
        ('csv', True, '--csv'), ('csv', False, '--no-csv'),
        ('netcdf', True, '--netcdf'), ('netcdf', False, '--no-netcdf'),
    ])
    def test_format_options_are_passed_through(self, tmp_path, option, value,
                                               flag):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', experiment='historical')
        cmd, _ = build_command(make_args(root, **{option: value}), unit,
                               CORE, {})
        assert flag in cmd

    def test_unset_format_options_are_not_passed_through(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, configid='C001', experiment='historical')
        cmd, _ = build_command(make_args(root), unit, CORE, {})
        assert '--csv' not in cmd
        assert '--no-csv' not in cmd
        assert '--netcdf' not in cmd
        assert '--no-netcdf' not in cmd

    def test_scenario_unknown_to_the_table_uses_a_declared_link(self, tmp_path):
        """A PPE projection pairs only as declared: by --hist-links, not by
        its configid's number."""
        root = str(tmp_path)
        make_unit(root, exp_group='PPE', configid='P001',
                  experiment='historical', years='1850-2014')
        unit = make_unit(root, exp_group='PPE', configid='P002',
                         experiment='ssp585')
        args = make_args(root, hist_links='links.csv')
        links = {('ISMIP7', 'SYNTH1', 'P002'): ('P001', None)}
        cmd, note = build_command(args, unit, CORE, links)
        assert cmd is not None
        assert cmd[cmd.index('--hist-configid') + 1] == 'P001'
        assert cmd[cmd.index('--hist-exp-group') + 1] == 'PPE'
        assert cmd[cmd.index('--exp-group') + 1] == 'PPE'

    def test_a_link_for_another_model_is_not_used(self, tmp_path):
        """One links file serves a whole batch: the model has to match."""
        root = str(tmp_path)
        make_unit(root, model='OTHER1', exp_group='PPE', configid='P001',
                  experiment='historical', years='1850-2014')
        unit = make_unit(root, model='SYNTH1', exp_group='PPE', configid='P007',
                         experiment='ssp585')
        links = {('ISMIP7', 'OTHER1', 'P007'): ('P001', None)}
        cmd, note = build_command(make_args(root), unit, CORE, links)
        assert cmd is None
        assert 'no historical run is defined for P007' in note

    def test_link_can_point_into_another_exp_group(self, tmp_path):
        """An ESM projection referencing the CORE historical run names the
        group explicitly in its link."""
        root = str(tmp_path)
        make_unit(root, configid='C001', experiment='historical',
                  years='1850-2014')
        unit = make_unit(root, exp_group='ESM', configid='E005',
                         experiment='ssp126')
        links = {('ISMIP7', 'SYNTH1', 'E005'): ('C001', 'CORE')}
        cmd, note = build_command(make_args(root), unit, CORE, links)
        assert cmd is not None
        assert cmd[cmd.index('--hist-configid') + 1] == 'C001'
        assert cmd[cmd.index('--hist-exp-group') + 1] == 'CORE'

    def test_projection_without_a_link_is_skipped(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, exp_group='PPE', configid='P007',
                         experiment='ssp585')
        cmd, note = build_command(make_args(root), unit, CORE, {})
        assert cmd is None
        assert 'no historical run is defined for P007' in note
        assert '--hist-links' in note

    def test_link_to_a_missing_historical_is_skipped(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, exp_group='PPE', configid='P007',
                         experiment='ssp585')
        links = {('ISMIP7', 'SYNTH1', 'P007'): ('P001', None)}
        cmd, note = build_command(make_args(root), unit, CORE, links)
        assert cmd is None and 'no historical P001' in note

    def test_link_to_itself_is_refused(self, tmp_path):
        root = str(tmp_path)
        unit = make_unit(root, exp_group='PPE', configid='P007',
                         experiment='ssp585')
        links = {('ISMIP7', 'SYNTH1', 'P007'): ('P007', None)}
        cmd, note = build_command(make_args(root), unit, CORE, links)
        assert cmd is None
        assert 'paired against itself' in note

    def test_a_link_never_overrides_a_table_entry(self, tmp_path):
        """The CORE table always wins: a links row for a configid the table
        lists is ignored."""
        root = str(tmp_path)
        make_unit(root, configid='C001', experiment='historical',
                  years='1850-2014')
        unit = make_unit(root, configid='C003', experiment='ssp370')
        links = {('ISMIP7', 'SYNTH1', 'C003'): ('P001', 'PPE')}
        cmd, note = build_command(make_args(root), unit, CORE, links)
        assert cmd is not None
        assert cmd[cmd.index('--hist-configid') + 1] == 'C001'
        assert cmd[cmd.index('--hist-exp-group') + 1] == 'CORE'
        assert 'hist C001' in note

    def test_self_paired_scenario_ignores_a_declared_link(self, tmp_path):
        """historical is its own reference; a links row does not change
        that."""
        root = str(tmp_path)
        unit = make_unit(root, exp_group='PPE', configid='P001',
                         experiment='historical', years='1850-2014')
        links = {('ISMIP7', 'SYNTH1', 'P001'): ('P009', None)}
        cmd, note = build_command(make_args(root), unit, CORE, links)
        assert cmd is not None
        assert cmd[cmd.index('--hist-configid') + 1] == 'P001'
        assert 'self-paired' in note


class TestKeepUnit:
    UNIT = ('NORCE', 'CISM', 'ESM', 'E001', '/path')

    @pytest.mark.parametrize('option,value,kept', [
        ('exp_group', 'ESM', True), ('exp_group', 'CORE', False),
        ('groups', 'NORCE', True), ('groups', 'VUW', False),
        ('groups', 'VUW,NORCE', True),
        ('models', 'CISM', True), ('models', 'PISM1', False),
        ('configids', 'E001', True), ('configids', 'E002', False),
    ])
    def test_filters(self, option, value, kept):
        args = make_args('/root', **{option: value})
        assert keep_unit(args, self.UNIT) is kept

    def test_no_filters_keeps_everything(self):
        assert keep_unit(make_args('/root'), self.UNIT) is True


class TestUnitStatus:
    def test_success(self, tmp_path):
        assert unit_status(0, str(tmp_path / 'x.log')) == 'OK'

    def test_crash(self, tmp_path):
        assert unit_status(1, str(tmp_path / 'x.log')) == 'FAIL: exit 1'

    def test_skip_reason_is_lifted_from_the_log(self, tmp_path):
        log = tmp_path / 'x.log'
        log.write_text('noise\nSKIP: AIS a/b/CORE/C001 -- missing topg\n')
        assert unit_status(2, str(log)) == \
            'SKIP: AIS a/b/CORE/C001 -- missing topg'

    def test_skip_without_a_log_still_reports_a_skip(self, tmp_path):
        assert unit_status(2, str(tmp_path / 'gone.log')) == 'SKIP: (see log)'


class TestFormatReport:
    def test_counts_each_category(self):
        results = [('a', 'OK', ''), ('b', 'SKIP: nope', ''),
                   ('c', 'FAIL: exit 1', ''), ('d', 'DRY-RUN', '')]
        report = format_report(make_args('/root'), '20260101T000000', results)
        assert 'ok: 1' in report
        assert 'skipped: 2' in report
        assert 'failed: 1' in report
        assert 'units: 4' in report


class TestParser:
    def test_region_is_required(self):
        with pytest.raises(SystemExit):
            build_parser().parse_args(['--modelpath', '/root'])

    def test_modelpath_is_required(self):
        with pytest.raises(SystemExit):
            build_parser().parse_args(['--region', 'AIS'])

    def test_no_csv_with_no_netcdf_is_an_error(self, tmp_path):
        """It would otherwise launch every unit to write nothing."""
        with pytest.raises(SystemExit) as exc:
            main(['--region', 'AIS', '--modelpath', str(tmp_path),
                  '--no-csv', '--no-netcdf'])
        assert exc.value.code == 2

    def test_missing_hist_links_file_is_an_error(self, tmp_path):
        """The batch would otherwise skip every unpaired experiment on a
        typo in the path."""
        with pytest.raises(SystemExit) as exc:
            main(['--region', 'AIS', '--modelpath', str(tmp_path),
                  '--hist-links', str(tmp_path / 'nope.csv')])
        assert exc.value.code == 2

    def test_hist_links_file_without_usable_rows_is_an_error(self, tmp_path):
        with pytest.raises(SystemExit) as exc:
            main(['--region', 'AIS', '--modelpath', str(tmp_path),
                  '--hist-links',
                  str(self._links_file(
                      tmp_path, 'group,model,configid,hist_configid\n'
                                'ISMIP7,SYNTH1,P007\n'))])
        assert exc.value.code == 2

    @staticmethod
    def _links_file(tmp_path, text):
        path = tmp_path / 'links.csv'
        path.write_text(text)
        return path


class TestMainDryRun:
    """The parse -> links -> plan -> summary wiring, end to end."""

    def test_links_pair_ppe_projections_end_to_end(self, tmp_path, capsys):
        root = str(tmp_path / 'models')
        make_unit(root, exp_group='PPE', configid='P001',
                  experiment='historical', years='1850-2014')
        make_unit(root, exp_group='PPE', configid='P007',
                  experiment='ssp585')
        links = self._links_file(
            tmp_path, 'group,model,configid,hist_configid\n'
                      'ISMIP7,SYNTH1,P007,P001\n')
        rc = main(['--region', 'AIS', '--modelpath', root, '--dry-run',
                   '--hist-links', str(links),
                   '--log-dir', str(tmp_path / 'logs')])
        out = capsys.readouterr().out
        assert rc == 0
        assert '[PLAN] ISMIP7/SYNTH1/PPE/P001 -- self-paired (historical)' \
            in out
        assert '[PLAN] ISMIP7/SYNTH1/PPE/P007 -- ssp585 -> hist P001' in out
        # The summary is written even for a dry run.
        assert any((tmp_path / 'logs').glob('ensemble_AIS_*.log'))

    def test_links_pair_each_model_to_its_own_historical(self, tmp_path,
                                                        capsys):
        """One links file over two models: each P007 pairs within its model.

        A links file keyed by configid alone would have given both models
        the same historical run.
        """
        root = str(tmp_path / 'models')
        make_unit(root, model='SYNTH1', exp_group='PPE', configid='P001',
                  experiment='historical', years='1850-2014')
        make_unit(root, model='SYNTH1', exp_group='PPE', configid='P007',
                  experiment='ssp585')
        make_unit(root, model='SYNTH2', exp_group='PPE', configid='P003',
                  experiment='historical', years='1850-2014')
        make_unit(root, model='SYNTH2', exp_group='PPE', configid='P007',
                  experiment='ssp585')
        links = self._links_file(
            tmp_path, 'group,model,configid,hist_configid\n'
                      'ISMIP7,SYNTH1,P007,P001\n'
                      'ISMIP7,SYNTH2,P007,P003\n')
        rc = main(['--region', 'AIS', '--modelpath', root, '--dry-run',
                   '--hist-links', str(links),
                   '--log-dir', str(tmp_path / 'logs')])
        out = capsys.readouterr().out
        assert rc == 0
        assert '[PLAN] ISMIP7/SYNTH1/PPE/P007 -- ssp585 -> hist P001' in out
        assert '[PLAN] ISMIP7/SYNTH2/PPE/P007 -- ssp585 -> hist P003' in out

    def test_unlinked_ppe_projections_are_skipped_end_to_end(self, tmp_path,
                                                             capsys):
        root = str(tmp_path / 'models')
        make_unit(root, exp_group='PPE', configid='P007',
                  experiment='ssp585')
        rc = main(['--region', 'AIS', '--modelpath', root, '--dry-run',
                   '--log-dir', str(tmp_path / 'logs')])
        out = capsys.readouterr().out
        assert rc == 0
        assert '[SKIP] ISMIP7/SYNTH1/PPE/P007' in out
        assert '--hist-links' in out

    @staticmethod
    def _links_file(tmp_path, text):
        path = tmp_path / 'links.csv'
        path.write_text(text)
        return path
