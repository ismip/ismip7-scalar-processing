"""End-to-end tests of the scalar processing.

Each test runs the real command line over a synthetic submission written by
``tests.synthetic`` and reads the output back.  Together they replace the
``manual-tests`` scripts of earlier versions, which needed a submission tree
nobody had in CI.
"""

from __future__ import annotations

import csv
import glob
import os
import shutil
from types import SimpleNamespace

import netCDF4 as nc
import numpy as np
import pytest

from ismip7_scalars.scalars import (
    _hist_times_on_exp_axis,
    build_parser,
    main,
    resolve_hist_n_out,
    settings_from_args,
)
from ismip7_scalars.variables import variable_metadata
from tests import synthetic

BASE_ARGS = ['--region', 'AIS', '--experiment', 'ssp585', '--configid',
             'C007', '--hist', 'historical', '--hist-configid', 'C001']


def run_scalars(submission, outpath, *extra):
    """Run the tool over the fixture submission.  Returns its exit code."""
    argv = BASE_ARGS + [
        '--datapath', submission.datapath,
        '--modelpath', submission.modelpath,
        '--outpath', str(outpath),
    ] + list(extra)
    return main(argv)


def nc_dir(outpath):
    """Where the run's NetCDF output lands, mirroring the model tree."""
    return os.path.join(str(outpath), 'nc', 'AIS', 'ISMIP7', 'SYNTH1', 'CORE',
                        'C007')


def read_series(outpath, varname, mask=None):
    """Read one output variable and its dates back."""
    pattern = os.path.join(nc_dir(outpath),
                           f'{varname}_{mask + "_" if mask else ""}*.nc')
    matches = glob.glob(pattern)
    assert len(matches) == 1, f'{pattern} matched {matches}'
    with nc.Dataset(matches[0]) as ds:
        tv = ds.variables['time']
        dates = nc.num2date(tv[:], tv.units, calendar=tv.calendar)
        return np.array(ds.variables[varname][:]), [d.year for d in dates]


@pytest.fixture
def default_run(submission, tmp_path):
    """One run with every default, shared by the tests that only read it."""
    assert run_scalars(submission, tmp_path) == 0
    return tmp_path


# ---------------------------------------------------------------------------
# Argument resolution


class TestSettings:
    def test_output_format_options_default_to_existing_switches(self):
        args = build_parser().parse_args(['--region', 'AIS'])
        settings = settings_from_args(args)
        assert settings.csv_enabled is None
        assert settings.netcdf_enabled is None

    @pytest.mark.parametrize('option,value', [
        ('--csv', True), ('--no-csv', False),
        ('--netcdf', True), ('--no-netcdf', False),
    ])
    def test_output_format_options_are_independent(self, option, value):
        args = build_parser().parse_args(['--region', 'AIS', option])
        settings = settings_from_args(args)
        if option.endswith('csv'):
            assert settings.csv_enabled is value
            assert settings.netcdf_enabled is None
        else:
            assert settings.netcdf_enabled is value
            assert settings.csv_enabled is None

    def test_exp_group_defaults_from_the_configid(self):
        args = build_parser().parse_args(['--region', 'AIS', '--configid',
                                          'E001'])
        assert settings_from_args(args).exp_group == 'ESM'

    def test_explicit_exp_group_wins(self):
        args = build_parser().parse_args(['--region', 'AIS', '--configid',
                                          'E001', '--exp-group', 'PPE'])
        assert settings_from_args(args).exp_group == 'PPE'

    def test_hist_configid_defaults_to_configid(self):
        args = build_parser().parse_args(['--region', 'AIS', '--configid',
                                          'C007'])
        assert settings_from_args(args).hist_configid == 'C007'

    def test_hist_defaults_to_exp_for_ocx(self):
        """``ocx`` (C011) is its own reference, so --hist follows it and the
        reference year defaults to 2015, the end of nominal 2014."""
        args = build_parser().parse_args(['--region', 'GrIS', '--experiment',
                                          'ocx', '--configid', 'C011'])
        settings = settings_from_args(args)
        assert settings.hist == 'ocx'
        assert settings.hist_configid == 'C011'
        assert settings.refyear == 2015

    def test_hist_still_defaults_to_historical_for_ctrl(self):
        """``ctrl`` is a projection: it pairs with a historical run, never
        with itself, so --hist stays 'historical' without --hist-configid."""
        args = build_parser().parse_args(['--region', 'GrIS', '--experiment',
                                          'ctrl', '--configid', 'C009'])
        assert settings_from_args(args).hist == 'historical'

    def test_params_path_defaults_to_modelpath(self):
        args = build_parser().parse_args(['--region', 'AIS', '--modelpath',
                                          '/models'])
        settings = settings_from_args(args)
        assert settings.params_path == '/models'
        assert settings.params_file == \
            '/models/ISMIP7/SYNTH1/params.nc'

    def test_paths_default_relative_to_the_working_directory(self):
        """An installed tool has no repository root to hang defaults off."""
        args = build_parser().parse_args(['--region', 'GrIS'])
        settings = settings_from_args(args, cwd='/work')
        assert settings.datapath == '/work/Data/GrIS'
        assert settings.modelpath == '/work/Models/GrIS'
        assert settings.outpath == '/work/Output'

    def test_region_defaults_differ(self):
        ais = settings_from_args(
            build_parser().parse_args(['--region', 'AIS']))
        gris = settings_from_args(
            build_parser().parse_args(['--region', 'GrIS']))
        assert ais.exp == 'ssp585'
        assert gris.exp == 'ctrl'

    def test_ism_member_id_is_an_alias_for_modelid(self):
        args = build_parser().parse_args(['--region', 'AIS',
                                          '--ism-member-id', 'm042'])
        assert settings_from_args(args).modelid == 'm042'

    def test_output_paths_mirror_the_model_tree(self):
        args = build_parser().parse_args(
            ['--region', 'AIS', '--configid', 'C007', '--outpath', '/out'])
        settings = settings_from_args(args)
        assert settings.ncpath == \
            '/out/nc/AIS/ISMIP7/SYNTH1/CORE/C007'
        assert settings.csvpath == '/out/csv'


class TestResolveHistNOut:
    @pytest.mark.parametrize('histout,expected', [
        (0, 0), (1, 1), (3, 3), (-1, 5),
    ])
    def test_modes(self, histout, expected):
        assert resolve_hist_n_out(histout, 5, exp_is_hist=False) == expected

    def test_clamped_to_the_run_length(self, capsys):
        assert resolve_hist_n_out(9999, 5, exp_is_hist=False) == 5
        assert 'Warning' in capsys.readouterr().out

    def test_nothing_prepended_when_exp_is_hist(self):
        """The historical run already writes its own full length."""
        assert resolve_hist_n_out(-1, 5, exp_is_hist=True) == 0


class TestHistTimesOnExpAxis:
    def test_identical_encodings_pass_through_untouched(self):
        values = np.array([0.0, 365.0])
        out = _hist_times_on_exp_axis(values, 'days since 1850-01-01',
                                      'noleap', 'days since 1850-01-01',
                                      'noleap')
        np.testing.assert_array_equal(out, values)

    def test_different_origins_are_converted(self):
        """Two runs need not share a time origin; raw values would misplace one.

        60 days after 2000-01-01 is 54 785 days after 1850-01-01 in the noleap
        calendar (150 years of 365 days, plus 60).
        """
        out = _hist_times_on_exp_axis(np.array([60.0]),
                                      'days since 2000-01-01', 'noleap',
                                      'days since 1850-01-01', 'noleap')
        assert out[0] == pytest.approx(150 * 365 + 60)


# ---------------------------------------------------------------------------
# What a default run produces


class TestDefaultRun:
    def test_exit_code(self, default_run):
        assert os.path.isdir(nc_dir(default_run))

    @pytest.mark.parametrize('varname', [
        'slvaf', 'slg20', 'sla20',                       # SLC
        'lim', 'limnsw', 'iareagr', 'iareafl',           # ST
        'tendacabf',                                     # FL
    ])
    def test_variable_is_written(self, default_run, varname):
        values, _ = read_series(default_run, varname)
        assert len(values) > 0

    def test_gic_variant_is_csv_only_by_default(self, default_run):
        """The GIC-masked SLC goes to CSV; only the plain variant gets NetCDF."""
        assert glob.glob(os.path.join(nc_dir(default_run),
                                      'slvaf-gic_*.nc')) == []
        matches = glob.glob(os.path.join(str(default_run), 'csv',
                                         'sl_*.csv'))
        assert len(matches) == 1
        with open(matches[0], newline='') as f:
            rows = list(csv.reader(f))
        scalars = {row[rows[0].index('scalar')] for row in rows[1:]}
        assert 'slvaf-gic' in scalars
        assert 'slvaf' in scalars

    def test_whole_sheet_filename_carries_no_mask_name(self, default_run):
        names = [os.path.basename(p)
                 for p in glob.glob(os.path.join(nc_dir(default_run),
                                                 'slvaf_*.nc'))]
        assert names == ['slvaf_AIS_ISMIP7_SYNTH1_m001_CESM2-WACCM_f001'
                         '_ssp585_C007_2010-2020.nc']

    def test_filename_year_range_is_nominal(self, default_run):
        """The stem's years are nominal; the ST timestamps are a year later."""
        _, years = read_series(default_run, 'slvaf')
        assert years == list(range(2011, 2022))

    def test_slc_is_zero_at_the_reference_timestep(self, default_run):
        """With no --refyear the reference is the last historical timestep."""
        for varname in ('slvaf', 'slg20', 'sla20'):
            values, years = read_series(default_run, varname)
            idx = years.index(2015)  # nominal 2014, the last hist year
            assert abs(float(values[idx])) < 1e-12, varname

    def test_thinning_ice_raises_sea_level(self, default_run):
        """The synthetic run thins monotonically, so SLC must rise throughout."""
        for varname in ('slvaf', 'slg20', 'sla20'):
            values, _ = read_series(default_run, varname)
            assert np.all(np.diff(values) > 0), varname

    def test_before_the_reference_slc_is_negative(self, default_run):
        values, _ = read_series(default_run, 'slvaf')
        assert values[0] < 0

    def test_land_ice_mass_decreases(self, default_run):
        lim, _ = read_series(default_run, 'lim')
        assert np.all(np.diff(lim) < 0)

    def test_limnsw_never_exceeds_lim(self, default_run):
        """Ice not displacing sea water is a subset of all the ice."""
        lim, _ = read_series(default_run, 'lim')
        limnsw, _ = read_series(default_run, 'limnsw')
        assert np.all(limnsw <= lim + 1e-6 * np.abs(lim))

    def test_grounded_and_floating_areas_are_disjoint_and_bounded(
            self, default_run):
        gr, _ = read_series(default_run, 'iareagr')
        fl, _ = read_series(default_run, 'iareafl')
        total = (synthetic.NY * synthetic.NX) * synthetic.DX ** 2
        assert np.all(gr >= 0) and np.all(fl >= 0)
        assert np.all(gr + fl <= total * (1 + 1e-12))

    def test_flux_time_axis_uses_nominal_years_directly(self, default_run):
        """FL timestamps sit at Jul 1 of year N, not Jan 1 of N+1."""
        _, years = read_series(default_run, 'tendacabf')
        assert years == list(range(2010, 2021))

    def test_absent_flux_variables_are_reported_not_fatal(self, submission,
                                                          tmp_path, capsys):
        assert run_scalars(submission, tmp_path) == 0
        out = capsys.readouterr().out
        assert 'Skipped scalars' in out
        assert 'tendlicalvf' in out
        assert 'tendacabf' not in out.split('Skipped scalars')[1]


class TestOutputMetadata:
    """Every scalar this package writes is itself a requested ISMIP7 variable,
    so its attributes have to be the ones the data request gives it -- which is
    what the compliance checker will look for."""

    def _attrs(self, outpath, varname):
        matches = glob.glob(os.path.join(nc_dir(outpath), f'{varname}_*.nc'))
        assert len(matches) == 1
        with nc.Dataset(matches[0]) as ds:
            var = ds.variables[varname]
            return {name: var.getncattr(name) for name in var.ncattrs()}

    @pytest.mark.parametrize('varname', ['lim', 'limnsw', 'iareagr',
                                         'iareafl', 'tendacabf'])
    def test_attributes_come_from_the_data_request(self, default_run,
                                                   varname):
        standard_name, units, long_name = variable_metadata(varname)
        attrs = self._attrs(default_run, varname)
        assert attrs['standard_name'] == standard_name
        assert attrs['units'] == units
        assert attrs['long_name'] == long_name

    def test_standard_name_is_written(self, default_run):
        """It used to be absent, with the standard name put in long_name
        instead; the checker reports a missing standard_name as an error."""
        assert 'standard_name' in self._attrs(default_run, 'lim')

    def test_long_name_is_the_data_request_long_name(self, default_run):
        assert self._attrs(default_run, 'lim')['long_name'] == \
            'Total ice mass'

    def test_sea_level_variables_carry_no_standard_name(self, default_run):
        """They are derived here rather than requested from a model, so there
        is no data request entry to take one from."""
        attrs = self._attrs(default_run, 'slvaf')
        assert 'standard_name' not in attrs
        assert attrs['units'] == 'm'
        assert attrs['long_name'] == 'Sea level contribution based on Vaf'

    def _ds(self, outpath, varname):
        matches = glob.glob(os.path.join(nc_dir(outpath), f'{varname}_*.nc'))
        assert len(matches) == 1
        return nc.Dataset(matches[0])

    def test_checker_global_attrs_are_copied_from_the_input(self, default_run):
        """The compliance checker requires group, model, contact_name,
        contact_email and crs on every file; they are copied from the model
        files, which carry them."""
        with self._ds(default_run, 'iareafl') as ds:
            assert ds.group == 'ISMIP7'
            assert ds.model == 'SYNTH1'
            assert ds.contact_name == 'Synthetic Contact'
            assert ds.contact_email == 'synthetic@example.org'
            assert ds.crs == 'epsg:3031'

    def test_variables_are_single_precision_with_default_fill(self,
                                                              default_run):
        """The checker errors on float64 variables and on a missing
        ``_FillValue``; both must be right on every output file."""
        with self._ds(default_run, 'iareafl') as ds:
            assert ds.variables['iareafl'].dtype == np.float32
            assert ds.variables['time'].dtype == np.float32
            assert ds.variables['iareafl']._FillValue == \
                nc.default_fillvals['f4']

    def test_missing_input_attrs_warn_but_do_not_stop_the_run(
            self, submission, tmp_path, capsys):
        """A submission without the global attributes still gets output; the
        warning points at what the checker will reject."""
        submission = _copied_submission(submission, tmp_path)
        lithk = glob.glob(os.path.join(submission.modelpath, 'ISMIP7',
                                       'SYNTH1', 'CORE', 'C007',
                                       'lithk_*.nc'))[0]
        with nc.Dataset(lithk, 'a') as ds:
            ds.delncattr('crs')
            ds.delncattr('contact_email')
        assert run_scalars(submission, tmp_path) == 0
        out = capsys.readouterr().out
        assert 'missing global attributes' in out
        assert "'crs'" in out and "'contact_email'" in out
        with self._ds(tmp_path, 'lim') as ds:
            assert 'crs' not in ds.ncattrs()
            assert 'group' in ds.ncattrs()

    def _edit_exp_input(self, submission, tmp_path, pattern, email):
        """Set ``contact_email`` on one exp input file of a writable copy."""
        submission = _copied_submission(submission, tmp_path)
        path = glob.glob(os.path.join(submission.modelpath, 'ISMIP7',
                                      'SYNTH1', 'CORE', 'C007',
                                      pattern))[0]
        with nc.Dataset(path, 'a') as ds:
            ds.contact_email = email
        return submission

    def test_fl_attrs_come_from_their_own_flux_file(self, submission,
                                                    tmp_path):
        """Each flux scalar inherits the required global attrs from the
        flux input file it integrates, not from lithk."""
        submission = self._edit_exp_input(submission, tmp_path, 'acabf_*.nc',
                                          'flux-file@example.org')
        assert run_scalars(submission, tmp_path) == 0
        with self._ds(tmp_path, 'tendacabf') as ds:
            assert ds.contact_email == 'flux-file@example.org'
        with self._ds(tmp_path, 'slvaf') as ds:
            assert ds.contact_email == 'synthetic@example.org'

    def test_area_attrs_come_from_the_mask_file(self, submission, tmp_path):
        """iareagr inherits the sftgrf file's required global attrs and
        iareafl the sftflf file's; lim stays lithk-sourced."""
        submission = _copied_submission(submission, tmp_path)
        for pattern, email in (('sftgrf_*.nc', 'grf-file@example.org'),
                               ('sftflf_*.nc', 'flf-file@example.org')):
            path = glob.glob(os.path.join(submission.modelpath, 'ISMIP7',
                                          'SYNTH1', 'CORE', 'C007',
                                          pattern))[0]
            with nc.Dataset(path, 'a') as ds:
                ds.contact_email = email
        assert run_scalars(submission, tmp_path) == 0
        with self._ds(tmp_path, 'iareagr') as ds:
            assert ds.contact_email == 'grf-file@example.org'
        with self._ds(tmp_path, 'iareafl') as ds:
            assert ds.contact_email == 'flf-file@example.org'
        with self._ds(tmp_path, 'lim') as ds:
            assert ds.contact_email == 'synthetic@example.org'

    def _drop_time_long_name(self, submission, tmp_path, pattern):
        """Remove ``time:long_name`` from one input file of a writable copy.

        It is not CF-mandatory, so submissions omit it (Issue #19).
        """
        submission = _copied_submission(submission, tmp_path)
        path = glob.glob(os.path.join(submission.modelpath, 'ISMIP7',
                                      'SYNTH1', 'CORE', 'C007', pattern))[0]
        with nc.Dataset(path, 'a') as ds:
            ds.variables['time'].delncattr('long_name')
        return submission

    def test_missing_time_long_name_falls_back_and_does_not_crash(
            self, submission, tmp_path):
        """Issue #19: ``time`` without ``long_name`` used to raise
        ``AttributeError`` and no scalar was written."""
        submission = self._drop_time_long_name(submission, tmp_path,
                                               'lithk_*.nc')
        assert run_scalars(submission, tmp_path) == 0
        with self._ds(tmp_path, 'lim') as ds:
            assert ds.variables['time'].long_name == 'time'

    def test_missing_flux_time_long_name_falls_back_too(self, submission,
                                                        tmp_path):
        """The flux inputs have their own time axis; it used to crash there
        as well."""
        submission = self._drop_time_long_name(submission, tmp_path,
                                               'acabf_*.nc')
        assert run_scalars(submission, tmp_path) == 0
        with self._ds(tmp_path, 'tendacabf') as ds:
            assert ds.variables['time'].long_name == 'time'


def _rewrite_fl_bounds(path, mode):
    """Rebuild an FL input file with its time bounds mutated.

    netCDF4 cannot delete a variable in place, so the file is copied with
    ``time_bounds`` removed (``mode='remove'``), stored as (nv, time)
    (``mode='transpose'``), stored as (bnds, time) (``mode='transpose_bnds'``),
    or with one cell masked out (``mode='mask'``).
    """
    with nc.Dataset(path) as src, \
            nc.Dataset(path + '.tmp', 'w', format='NETCDF4') as dst:
        dst.setncatts({a: src.getncattr(a) for a in src.ncattrs()})
        for name, dim in src.dimensions.items():
            dst.createDimension(name, None if dim.isunlimited() else len(dim))
        if mode == 'transpose_bnds':
            dst.createDimension('bnds', 2)
        for name, var in src.variables.items():
            if name == 'time_bounds' and mode == 'remove':
                continue
            dims, data = var.dimensions, var[:]
            if name == 'time_bounds' and mode in ('transpose',
                                                  'transpose_bnds'):
                bnds = 'bnds' if mode == 'transpose_bnds' else 'nv'
                dims, data = (bnds, 'time'), data.T
            if name == 'time_bounds' and mode == 'mask':
                data = np.ma.masked_array(
                    data, mask=(np.arange(data.size) == 0)
                    .reshape(data.shape))
            new = dst.createVariable(name, var.dtype, dims)
            attrs = {a: var.getncattr(a) for a in var.ncattrs()}
            if name == 'time' and mode == 'remove':
                attrs.pop('bounds', None)
            new.setncatts(attrs)
            new[:] = data
    os.replace(path + '.tmp', path)


def _fl_input(submission, configid):
    matches = glob.glob(os.path.join(submission.modelpath, 'ISMIP7',
                                     'SYNTH1', 'CORE', configid,
                                     'acabf_*.nc'))
    assert len(matches) == 1
    return matches[0]


def _copied_submission(submission, tmp_path):
    """A writable copy of the session fixture's model tree.

    The fixture is session-scoped because nothing in the suite modifies it --
    so tests that need a mutated input file work on their own copy instead of
    poisoning every later test.
    """
    dest = os.path.join(str(tmp_path), 'Models', 'AIS')
    shutil.copytree(submission.modelpath, dest)
    return SimpleNamespace(**{**vars(submission), 'modelpath': dest})


class TestFlTimeBounds:
    """FL outputs inherit the input files' time bounds verbatim."""

    def _tb(self, outpath, varname='tendacabf'):
        matches = glob.glob(os.path.join(nc_dir(outpath), f'{varname}_*.nc'))
        assert len(matches) == 1
        with nc.Dataset(matches[0]) as ds:
            assert ds.variables['time'].bounds == 'time_bounds'
            assert ds.variables['time_bounds'].dimensions == ('time', 'nv')
            return np.array(ds.variables['time_bounds'][:])

    def test_bounds_are_inherited_from_the_input(self, default_run):
        # The fixture's bounds are deliberately non-canonical (mid-month to
        # mid-month), so matching them proves inheritance, not coincidence.
        expected = synthetic.fl_bounds(range(2010, 2021))
        np.testing.assert_allclose(self._tb(default_run), expected)

    def test_st_outputs_carry_no_bounds(self, default_run):
        matches = glob.glob(os.path.join(nc_dir(default_run), 'lim_*.nc'))
        assert len(matches) == 1
        with nc.Dataset(matches[0]) as ds:
            assert 'time_bounds' not in ds.variables

    def test_transposed_input_layout_is_handled(self, submission, tmp_path):
        submission = _copied_submission(submission, tmp_path)
        path = _fl_input(submission, 'C007')
        _rewrite_fl_bounds(path, 'transpose')
        assert run_scalars(submission, tmp_path) == 0
        # The output axis is hist + exp; both carry the same bounds here.
        np.testing.assert_allclose(self._tb(tmp_path),
                                   synthetic.fl_bounds(range(2010, 2021)))

    def test_transposed_layout_with_other_dim_names_is_handled(
            self, submission, tmp_path):
        """Orientation comes from the dimension names, not a fixed 'nv'."""
        submission = _copied_submission(submission, tmp_path)
        path = _fl_input(submission, 'C007')
        _rewrite_fl_bounds(path, 'transpose_bnds')
        assert run_scalars(submission, tmp_path) == 0
        np.testing.assert_allclose(self._tb(tmp_path),
                                   synthetic.fl_bounds(range(2010, 2021)))

    def test_masked_bounds_omit_bounds_from_the_output(
            self, submission, tmp_path, capsys):
        """Bounds with missing cells are not written half-broken; the output
        gets no bounds at all."""
        submission = _copied_submission(submission, tmp_path)
        _rewrite_fl_bounds(_fl_input(submission, 'C007'), 'mask')
        assert run_scalars(submission, tmp_path) == 0
        out = capsys.readouterr().out
        assert 'missing values' in out
        with nc.Dataset(glob.glob(os.path.join(
                nc_dir(tmp_path), 'tendacabf_*.nc'))[0]) as ds:
            assert 'time_bounds' not in ds.variables
            assert 'bounds' not in ds.variables['time'].ncattrs()

    def test_hist_bounds_converted_when_time_units_differ(
            self, submission, tmp_path):
        """Hist bounds must land on the exp axis, like the timestamps do."""
        submission = _copied_submission(submission, tmp_path)
        path = _fl_input(submission, 'C001')
        shift = 150 * 365  # days since 1850-01-01 -> days since 2000-01-01
        with nc.Dataset(path, 'a') as ds:
            t = np.array(ds.variables['time'][:])
            tb = np.array(ds.variables['time_bounds'][:])
            ds.variables['time'].units = 'days since 2000-01-01'
            ds.variables['time'][:] = t - shift
            ds.variables['time_bounds'].units = 'days since 2000-01-01'
            ds.variables['time_bounds'][:] = tb - shift
        assert run_scalars(submission, tmp_path) == 0
        # The hist rows come back on the exp axis (their original encoding);
        # the exp rows were never touched by the shift.
        out_tb = self._tb(tmp_path)
        np.testing.assert_allclose(out_tb[:len(tb)], tb)
        np.testing.assert_allclose(out_tb[len(tb):],
                                   synthetic.fl_bounds(range(2015, 2021)))

    def test_missing_hist_bounds_omit_bounds_from_the_output(
            self, submission, tmp_path, capsys):
        """Bounds are written only when every contributing file has them."""
        submission = _copied_submission(submission, tmp_path)
        _rewrite_fl_bounds(_fl_input(submission, 'C001'), 'remove')
        assert run_scalars(submission, tmp_path) == 0
        assert 'C001' in capsys.readouterr().out
        with nc.Dataset(glob.glob(os.path.join(
                nc_dir(tmp_path), 'tendacabf_*.nc'))[0]) as ds:
            assert 'time_bounds' not in ds.variables
            assert 'bounds' not in ds.variables['time'].ncattrs()

    def test_missing_exp_bounds_warn_and_omit(self, submission, tmp_path,
                                              capsys):
        submission = _copied_submission(submission, tmp_path)
        _rewrite_fl_bounds(_fl_input(submission, 'C007'), 'remove')
        assert run_scalars(submission, tmp_path) == 0
        out = capsys.readouterr().out
        assert 'no time bounds' in out
        assert 'C007' in out
        with nc.Dataset(glob.glob(os.path.join(
                nc_dir(tmp_path), 'tendacabf_*.nc'))[0]) as ds:
            assert 'time_bounds' not in ds.variables
            assert 'bounds' not in ds.variables['time'].ncattrs()


class TestCsvOutput:
    def _read(self, outpath):
        matches = glob.glob(os.path.join(str(outpath), 'csv', 'sl_*.csv'))
        assert len(matches) == 1, f'sl_*.csv matched {matches}'
        with open(matches[0], newline='') as f:
            rows = list(csv.reader(f))
        return rows[0], rows[1:]

    def _record(self, outpath, scalar):
        header, rows = self._read(outpath)
        scalar_index = header.index('scalar')
        matches = [dict(zip(header, row)) for row in rows
                   if row[scalar_index] == scalar]
        assert len(matches) == 1, f'{scalar} matched {matches}'
        return header, matches[0]

    def test_one_header_and_six_variant_rows(self, default_run):
        header, rows = self._read(default_run)
        assert len(rows) == 6
        assert all(len(row) == len(header) for row in rows)
        assert {row[header.index('scalar')] for row in rows} == {
            'slvaf', 'slg20', 'sla20',
            'slvaf-gic', 'slg20-gic', 'sla20-gic',
        }

    def test_metadata_columns(self, default_run):
        _, record = self._record(default_run, 'slvaf')
        assert record['ice_source'] == 'AIS'
        assert record['group'] == 'ISMIP7'
        assert record['model'] == 'SYNTH1'
        assert record['model_variant'] == 'm001'
        assert record['scenario'] == 'ssp585'
        assert record['GCM'] == 'CESM2-WACCM'
        assert record['configid'] == 'C007'

    def test_region_column_is_the_display_name(self, default_run):
        _, record = self._record(default_run, 'slvaf')
        assert record['region'] == 'ais'

    def test_gic_variant_uses_scalar_column(self, default_run):
        _, record = self._record(default_run, 'slvaf-gic')
        assert record['region'] == 'ais'

    def test_years_outside_the_run_are_na(self, default_run):
        _, record = self._record(default_run, 'slvaf')
        assert record['y1850'] == 'NA'
        assert record['y2300'] == 'NA'

    @pytest.mark.parametrize('varname', ['slvaf', 'slg20', 'sla20'])
    def test_values_match_the_netcdf(self, default_run, varname):
        _, record = self._record(default_run, varname)
        values, years = read_series(default_run, varname)
        for value, year in zip(values, years):
            # The CSV is indexed by nominal year, the NetCDF by timestamp.
            assert float(record[f'y{year - 1}']) == pytest.approx(value)

    def test_basins_share_one_csv(self, submission, tmp_path):
        assert run_scalars(submission, tmp_path, '--basins') == 0
        header, rows = self._read(tmp_path)
        assert len(rows) == 132
        regions = {row[header.index('region')] for row in rows}
        assert len(regions) == 22

    def test_filename_names_the_mask_selection(self, submission, tmp_path):
        """A default run and a basins-only run must not overwrite each
        other."""
        assert run_scalars(submission, tmp_path) == 0
        assert run_scalars(submission, tmp_path, '--basins', '--no-mm') == 0
        names = sorted(os.path.basename(p) for p in
                       glob.glob(os.path.join(str(tmp_path), 'csv',
                                              'sl_*.csv')))
        assert len(names) == 2
        assert names[0].endswith('_basins.csv')
        assert names[1].endswith('_mm.csv')


class TestOutputFormatOptions:
    def test_no_netcdf_keeps_csv(self, submission, tmp_path):
        assert run_scalars(submission, tmp_path, '--no-netcdf') == 0
        assert glob.glob(os.path.join(str(tmp_path), 'csv', 'sl_*.csv'))
        assert glob.glob(os.path.join(str(tmp_path), 'nc', '**', '*.nc'),
                         recursive=True) == []

    def test_no_netcdf_skips_state_and_flux_entirely(self, submission,
                                                     tmp_path, capsys):
        """ST and FL have no CSV form, so with NetCDF off there is nothing to
        compute and no missing-input report to print."""
        assert run_scalars(submission, tmp_path, '--no-netcdf') == 0
        assert 'Skipped scalars' not in capsys.readouterr().out

    def test_no_csv_keeps_default_netcdf(self, submission, tmp_path):
        assert run_scalars(submission, tmp_path, '--no-csv') == 0
        assert glob.glob(os.path.join(str(tmp_path), 'csv', 'sl_*.csv')) == []
        assert glob.glob(os.path.join(nc_dir(tmp_path), 'slvaf_*.nc'))

    def test_netcdf_enables_gic_variant(self, submission, tmp_path):
        assert run_scalars(submission, tmp_path, '--netcdf') == 0
        assert glob.glob(os.path.join(nc_dir(tmp_path), 'slvaf-gic_*.nc'))

    def test_no_csv_with_no_netcdf_is_an_error(self, submission, tmp_path):
        """It would otherwise do all the work and write nothing."""
        with pytest.raises(SystemExit) as exc:
            run_scalars(submission, tmp_path, '--no-csv', '--no-netcdf')
        assert exc.value.code == 2


# ---------------------------------------------------------------------------
# Options


class TestHistout:
    @pytest.mark.parametrize('histout,expected_first_year', [
        (0, 2016),    # projection only; first ST timestamp is Jan 1 2016
        (1, 2015),    # one historical step
        (3, 2013),
        (-1, 2011),   # every historical step
    ])
    def test_prepended_length(self, submission, tmp_path, histout,
                              expected_first_year):
        assert run_scalars(submission, tmp_path, '--histout',
                           str(histout)) == 0
        _, years = read_series(tmp_path, 'slvaf')
        assert years[0] == expected_first_year
        assert years[-1] == 2021

    def test_more_than_available_uses_all_and_warns(self, submission,
                                                    tmp_path, capsys):
        assert run_scalars(submission, tmp_path, '--histout', '9999') == 0
        assert 'exceeds hist length' in capsys.readouterr().out
        _, years = read_series(tmp_path, 'slvaf')
        assert years[0] == 2011

    def test_histout_zero_starts_away_from_the_reference(self, submission,
                                                         tmp_path):
        assert run_scalars(submission, tmp_path, '--histout', '0') == 0
        values, _ = read_series(tmp_path, 'slvaf')
        assert abs(float(values[0])) > 1e-9

    def test_the_projection_values_do_not_depend_on_histout(self, submission,
                                                            tmp_path):
        """Prepending history must not change the projection it precedes."""
        out_none, out_all = tmp_path / 'none', tmp_path / 'all'
        assert run_scalars(submission, out_none, '--histout', '0') == 0
        assert run_scalars(submission, out_all, '--histout', '-1') == 0
        for varname in ('slvaf', 'slg20', 'sla20', 'lim'):
            none_values, _ = read_series(out_none, varname)
            all_values, _ = read_series(out_all, varname)
            np.testing.assert_allclose(all_values[-len(none_values):],
                                       none_values, rtol=1e-12, atol=1e-15)

    def test_filename_year_range_follows_the_output(self, submission,
                                                    tmp_path):
        assert run_scalars(submission, tmp_path, '--histout', '0') == 0
        names = [os.path.basename(p)
                 for p in glob.glob(os.path.join(nc_dir(tmp_path),
                                                 'slvaf_*.nc'))]
        assert names[0].endswith('_2015-2020.nc')


class TestRefyear:
    def test_reference_inside_the_historical_run(self, submission, tmp_path,
                                                 capsys):
        """--refyear names a *timestamp* year, one more than the nominal year."""
        assert run_scalars(submission, tmp_path, '--refyear', '2013') == 0
        for varname in ('slvaf', 'sla20'):
            values, years = read_series(tmp_path, varname)
            assert abs(float(values[years.index(2013)])) < 1e-12, varname

    def test_reference_inside_the_projection(self, submission, tmp_path,
                                             capsys):
        assert run_scalars(submission, tmp_path, '--refyear', '2018') == 0
        assert 'not found in hist' in capsys.readouterr().out
        for varname in ('slvaf', 'sla20'):
            values, years = read_series(tmp_path, varname)
            idx = years.index(2018)
            assert abs(float(values[idx])) < 1e-12, varname
            assert values[0] < 0 and values[-1] > 0

    def test_reference_in_neither_run_is_skipped(self, submission, tmp_path,
                                                 capsys):
        assert run_scalars(submission, tmp_path, '--refyear', '1900') == 2
        assert 'SKIP:' in capsys.readouterr().out

    def test_shifting_the_reference_shifts_the_whole_series(self, submission,
                                                            tmp_path):
        """VAF is measured against a reference state, so a different reference
        is a constant offset -- nothing about the trajectory changes."""
        a, b = tmp_path / 'a', tmp_path / 'b'
        assert run_scalars(submission, a, '--refyear', '2012') == 0
        assert run_scalars(submission, b, '--refyear', '2014') == 0
        va, _ = read_series(a, 'slvaf')
        vb, _ = read_series(b, 'slvaf')
        # f4 storage quantises the series, so the differences agree only to
        # single precision.
        np.testing.assert_allclose(np.diff(va), np.diff(vb), rtol=1e-6)


class TestBasins:
    def test_basins_sum_to_the_whole_sheet(self, submission, tmp_path):
        """The 18 IMBIE3 basins partition the grid, so their SLC must add up."""
        assert run_scalars(submission, tmp_path, '--basins') == 0
        for varname in ('slvaf', 'slg20', 'sla20', 'lim', 'iareagr'):
            whole, _ = read_series(tmp_path, varname, mask='ais')
            total = np.zeros_like(whole)
            for i in range(1, 19):
                part, _ = read_series(tmp_path, varname, mask=f'r{i:02d}')
                total += part
            np.testing.assert_allclose(total, whole, rtol=1e-6,
                                       atol=1e-6 * np.max(np.abs(whole)))

    def test_imbie_regions_sum_to_the_whole_sheet(self, submission, tmp_path):
        assert run_scalars(submission, tmp_path, '--basins') == 0
        whole, _ = read_series(tmp_path, 'slvaf', mask='ais')
        total = sum(read_series(tmp_path, 'slvaf', mask=name)[0]
                    for name in ('wais', 'eais', 'pina'))
        np.testing.assert_allclose(total, whole, rtol=1e-6,
                                   atol=1e-6 * np.max(np.abs(whole)))

    def test_basin_mode_names_the_whole_sheet_mask(self, submission,
                                                   tmp_path):
        """Without --basins the mm file has no mask field; with it, it does."""
        assert run_scalars(submission, tmp_path, '--basins') == 0
        assert glob.glob(os.path.join(nc_dir(tmp_path), 'slvaf_ais_*.nc'))
        assert glob.glob(os.path.join(nc_dir(tmp_path),
                                      'slvaf_AIS_*.nc')) == []

    def test_flux_scalars_are_split_too(self, submission, tmp_path):
        assert run_scalars(submission, tmp_path, '--basins') == 0
        whole, _ = read_series(tmp_path, 'tendacabf', mask='ais')
        total = np.zeros_like(whole)
        for i in range(1, 19):
            part, _ = read_series(tmp_path, 'tendacabf', mask=f'r{i:02d}')
            total += part
        np.testing.assert_allclose(total, whole, rtol=1e-10)


class TestNoMm:
    def test_skips_the_whole_sheet_integral(self, submission, tmp_path):
        """`--no-mm` used to be silently ignored, writing the mm output anyway."""
        assert run_scalars(submission, tmp_path, '--basins', '--no-mm') == 0
        assert glob.glob(os.path.join(nc_dir(tmp_path), 'slvaf_ais_*.nc')) \
            == []
        assert glob.glob(os.path.join(nc_dir(tmp_path), 'slvaf_r01_*.nc'))
        csv_files = glob.glob(os.path.join(str(tmp_path), 'csv', 'sl_*.csv'))
        assert len(csv_files) == 1
        with open(csv_files[0], newline='') as f:
            assert len(list(csv.reader(f))) == 127

    def test_without_basins_it_is_an_error(self, submission, tmp_path):
        """It would otherwise ask for no output at all."""
        with pytest.raises(SystemExit):
            run_scalars(submission, tmp_path, '--no-mm')


# ---------------------------------------------------------------------------
# Missing and malformed input


class TestMissingInput:
    def test_missing_experiment_directory_skips(self, submission, tmp_path,
                                                capsys):
        rc = run_scalars(submission, tmp_path, '--configid', 'C999')
        assert rc == 2
        assert 'SKIP:' in capsys.readouterr().out

    def test_missing_generic_data_skips(self, submission, tmp_path, capsys):
        rc = main(BASE_ARGS + ['--datapath', str(tmp_path / 'nothing'),
                               '--modelpath', submission.modelpath,
                               '--outpath', str(tmp_path)])
        assert rc == 2
        assert 'SKIP:' in capsys.readouterr().out

    def test_missing_params_skips_and_says_how_to_fix_it(self, tmp_path,
                                                         capsys):
        root = str(tmp_path / 'sub')
        datapath = synthetic.write_data_files(
            os.path.join(root, 'Data', 'AIS'))
        modelpath = os.path.join(root, 'Models', 'AIS')
        synthetic.write_experiment(modelpath, experiment='historical',
                                   configid='C001', start_year=2010,
                                   nyears=3)
        synthetic.write_experiment(modelpath, experiment='ssp585',
                                   configid='C007', start_year=2013,
                                   nyears=3)
        rc = main(BASE_ARGS + ['--datapath', datapath, '--modelpath',
                               modelpath, '--outpath', str(tmp_path / 'out')])
        assert rc == 2
        out = capsys.readouterr().out
        assert 'params.nc' in out
        assert 'ismip7-scalars-set-params' in out

    def test_missing_masks_skip_only_the_st_scalars(self, tmp_path, capsys):
        """SLC and FL do not use sftgrf/sftflf, so they are still written."""
        root = str(tmp_path / 'sub')
        datapath = synthetic.write_data_files(
            os.path.join(root, 'Data', 'AIS'))
        modelpath = os.path.join(root, 'Models', 'AIS')
        synthetic.write_params(modelpath)
        for experiment, configid, start in [('historical', 'C001', 2010),
                                            ('ssp585', 'C007', 2013)]:
            synthetic.write_experiment(
                modelpath, experiment=experiment, configid=configid,
                start_year=start, nyears=3,
                variables=('lithk', 'topg'), fluxes=('acabf',))
        outpath = tmp_path / 'out'
        assert main(BASE_ARGS + ['--datapath', datapath, '--modelpath',
                                 modelpath, '--outpath', str(outpath)]) == 0
        assert 'skipping ST scalars' in capsys.readouterr().out
        assert glob.glob(os.path.join(nc_dir(outpath), 'slvaf_*.nc'))
        assert glob.glob(os.path.join(nc_dir(outpath), 'tendacabf_*.nc'))
        assert glob.glob(os.path.join(nc_dir(outpath), 'lim_*.nc')) == []

    def test_ambiguous_model_file_skips(self, submission, tmp_path, capsys):
        """Two lithk files for one run: processing either would be a guess."""
        root = str(tmp_path / 'sub')
        datapath = synthetic.write_data_files(
            os.path.join(root, 'Data', 'AIS'))
        modelpath = os.path.join(root, 'Models', 'AIS')
        synthetic.write_params(modelpath)
        exppath = synthetic.write_experiment(
            modelpath, experiment='ssp585', configid='C007', start_year=2013,
            nyears=3)
        synthetic.write_experiment(modelpath, experiment='historical',
                                   configid='C001', start_year=2010, nyears=3)
        original = glob.glob(os.path.join(exppath, 'lithk_*.nc'))[0]
        with open(original, 'rb') as src:
            data = src.read()
        with open(original.replace('2013-2015', '2013-2016'), 'wb') as dst:
            dst.write(data)
        rc = main(BASE_ARGS + ['--datapath', datapath, '--modelpath',
                               modelpath, '--outpath', str(tmp_path / 'out')])
        assert rc == 2
        assert 'multiple files match' in capsys.readouterr().out


# ---------------------------------------------------------------------------
# --base-variants: volume above flotation from the ice base


WITH_BASE = ('lithk', 'topg', 'base', 'sftgrf', 'sftflf')


class TestBaseVariants:
    """slvafbase and slg20base take the ice base; see ``slc_vaf.get_vaf``."""

    def _write(self, root, variables=WITH_BASE):
        """Thin 1200 m of ice by 150 m a year, so that cells go from grounded
        to floating.  Returns ``(datapath, modelpath)``."""
        datapath = synthetic.write_data_files(os.path.join(root, 'Data',
                                                           'AIS'))
        modelpath = os.path.join(root, 'Models', 'AIS')
        synthetic.write_params(modelpath)
        for experiment, configid, start, initial in [
                ('historical', 'C001', 2010, 1200.0),
                ('ssp585', 'C007', 2013, 750.0)]:
            synthetic.write_experiment(
                modelpath, experiment=experiment, configid=configid,
                start_year=start, nyears=3, initial=initial,
                thinning_per_step=150.0, variables=variables)
        return datapath, modelpath

    def _run(self, root, outpath, capsys, *extra):
        """Run on the submission at ``root``.  Returns what it printed."""
        capsys.readouterr()
        assert main(BASE_ARGS + [
            '--datapath', os.path.join(root, 'Data', 'AIS'),
            '--modelpath', os.path.join(root, 'Models', 'AIS'),
            '--outpath', str(outpath), *extra]) == 0
        return capsys.readouterr().out

    def _scalars_in_csv(self, outpath):
        path, = glob.glob(os.path.join(str(outpath), 'csv', 'sl_*.csv'))
        with open(path, newline='') as f:
            rows = list(csv.reader(f))
        return [row[rows[0].index('scalar')] for row in rows[1:]]

    def test_not_written_by_default(self, tmp_path, capsys):
        root = str(tmp_path / 'sub')
        self._write(root)
        self._run(root, tmp_path / 'out', capsys)
        assert glob.glob(os.path.join(nc_dir(tmp_path / 'out'),
                                      '*base*.nc')) == []
        assert not any('base' in name
                       for name in self._scalars_in_csv(tmp_path / 'out'))

    def test_written_alongside_the_others(self, tmp_path, capsys):
        root = str(tmp_path / 'sub')
        self._write(root)
        outpath = tmp_path / 'out'
        self._run(root, outpath, capsys, '--base-variants')
        for varname in ('slvafbase', 'slg20base'):
            values, _ = read_series(outpath, varname)
            assert len(values) > 0
        assert glob.glob(os.path.join(nc_dir(outpath), 'sla20base*')) == []
        assert self._scalars_in_csv(outpath) == [
            'slvaf', 'slg20', 'sla20', 'slvafbase', 'slg20base',
            'slvaf-gic', 'slg20-gic', 'sla20-gic', 'slvafbase-gic',
            'slg20base-gic']

    def test_skipped_without_base(self, tmp_path, capsys):
        root = str(tmp_path / 'sub')
        self._write(root, variables=('lithk', 'topg', 'sftgrf', 'sftflf'))
        outpath = tmp_path / 'out'
        out = self._run(root, outpath, capsys, '--base-variants')
        assert 'base missing for exp and hist' in out
        assert 'Skipped scalars' in out
        assert glob.glob(os.path.join(nc_dir(outpath), '*base*.nc')) == []
        assert glob.glob(os.path.join(nc_dir(outpath), 'slvaf_*.nc'))

    def test_base_and_bed_agree_where_no_cell_is_partly_floating(
            self, tmp_path, capsys):
        """At a point the ice base and the bed give the same VAF, so a
        submission without partly floating cells gets the same answer."""
        root = str(tmp_path / 'sub')
        self._write(root)
        outpath = tmp_path / 'out'
        self._run(root, outpath, capsys, '--base-variants')
        for varname in ('slvaf', 'slg20'):
            a, _ = read_series(outpath, varname)
            b, _ = read_series(outpath, f'{varname}base')
            np.testing.assert_allclose(b, a, rtol=1e-10, atol=1e-12,
                                       err_msg=varname)

    def test_a_partly_floating_cell_is_measured_by_its_ice_base(
            self, tmp_path, capsys):
        """Raise the ice base of one grounded cell in the last year, as a
        shelf over half of it would.  The base variants gain exactly what the
        new base implies, and nothing else moves."""
        root = str(tmp_path / 'sub')
        self._write(root)
        before = tmp_path / 'before'
        self._run(root, before, capsys, '--base-variants')

        exppath = os.path.join(root, 'Models', 'AIS', 'ISMIP7', 'SYNTH1',
                               'CORE', 'C007')
        base_file, = glob.glob(os.path.join(exppath, 'base_*.nc'))
        # By the last year, column 4 is 450 m of ice grounded on a -367 m bed.
        j, i, new_base = 0, 4, -200.0
        with nc.Dataset(base_file, 'a') as ds:
            old_base = float(ds.variables['base'][-1, j, i])
            ds.variables['base'][-1, j, i] = new_base

        after = tmp_path / 'after'
        self._run(root, after, capsys, '--base-variants')

        rhoi, rhosw, rhofw = 917.0, 1027.0, 1000.0
        dvaf = (new_base - old_base) * rhosw / rhoi * synthetic.DX ** 2
        expected = {
            'slvafbase': -dvaf * rhoi / rhofw / 3.625e14,
            'slg20base': -dvaf * rhoi / rhosw / 3.625e14,
            'slvaf': 0.0, 'slg20': 0.0, 'sla20': 0.0, 'limnsw': 0.0,
        }
        # The output is single precision.
        for varname, change in expected.items():
            a, _ = read_series(before, varname)
            b, _ = read_series(after, varname)
            assert b[:-1] == pytest.approx(a[:-1], rel=1e-12), varname
            assert float(b[-1]) - float(a[-1]) == pytest.approx(
                change, rel=1e-4, abs=1e-15), varname


# ---------------------------------------------------------------------------
# The historical run processed on its own


class TestHistoricalRunAlone:
    def test_self_referenced_run(self, tmp_path):
        """With --experiment equal to --hist there is no separate reference."""
        root = str(tmp_path / 'sub')
        datapath = synthetic.write_data_files(
            os.path.join(root, 'Data', 'AIS'))
        modelpath = os.path.join(root, 'Models', 'AIS')
        synthetic.write_params(modelpath)
        synthetic.write_experiment(modelpath, experiment='historical',
                                   configid='C001', start_year=2010,
                                   nyears=4)
        outpath = tmp_path / 'out'
        rc = main(['--region', 'AIS', '--experiment', 'historical',
                   '--configid', 'C001', '--hist', 'historical',
                   '--hist-configid', 'C001', '--datapath', datapath,
                   '--modelpath', modelpath, '--outpath', str(outpath)])
        assert rc == 0
        ncpath = os.path.join(str(outpath), 'nc', 'AIS', 'ISMIP7', 'SYNTH1',
                              'CORE', 'C001')
        matches = glob.glob(os.path.join(ncpath, 'slvaf_*.nc'))
        assert len(matches) == 1
        with nc.Dataset(matches[0]) as ds:
            values = np.array(ds.variables['slvaf'][:])
        # Four timesteps, not four plus a prepended copy of themselves.
        assert len(values) == 4
        # The reference is the last timestep, so the series ends at zero.
        assert abs(float(values[-1])) < 1e-12
        assert values[0] < 0


class TestOcxRun:
    def test_ocx_defaults_its_reference_to_2015(self, tmp_path):
        """ocx (C011) is its own reference: it defaults to the state stamped
        2015-01-01, the end of nominal 2014 — the same point the projections
        measure from, and not the run's last step.

        Neither ``--hist`` nor ``--refyear`` is given on purpose: for a
        self-paired scenario, ``--hist`` follows the experiment and the
        reference year is the ocx default.
        """
        root = str(tmp_path / 'sub')
        datapath = synthetic.write_data_files(
            os.path.join(root, 'Data', 'GrIS'), region='GrIS')
        modelpath = os.path.join(root, 'Models', 'GrIS')
        synthetic.write_params(modelpath)
        synthetic.write_experiment(modelpath, region='GrIS',
                                   experiment='ocx', configid='C011',
                                   esm='ERA5', forcingid='f001',
                                   start_year=2012, nyears=5)
        outpath = tmp_path / 'out'
        rc = main(['--region', 'GrIS', '--experiment', 'ocx',
                   '--configid', 'C011', '--esm', 'ERA5',
                   '--datapath', datapath, '--modelpath', modelpath,
                   '--outpath', str(outpath)])
        assert rc == 0
        ncpath = os.path.join(str(outpath), 'nc', 'GrIS', 'ISMIP7', 'SYNTH1',
                              'CORE', 'C011')
        matches = glob.glob(os.path.join(ncpath, 'slvaf_*.nc'))
        assert len(matches) == 1
        with nc.Dataset(matches[0]) as ds:
            values = np.array(ds.variables['slvaf'][:])
            dates = nc.num2date(ds.variables['time'][:],
                                ds.variables['time'].units,
                                calendar=ds.variables['time'].calendar)
        years = [d.year for d in dates]
        # Five timesteps, not five plus a prepended copy of themselves.
        assert len(values) == 5
        assert years == [2013, 2014, 2015, 2016, 2017]
        # 2015 (end of nominal 2014) is the reference, so the series is zero
        # there and the run thins through it: negative before, positive after.
        idx = years.index(2015)
        assert abs(float(values[idx])) < 1e-12
        assert values[0] < 0
        assert values[-1] > 0


class TestVersionAndHelp:
    def test_version(self, capsys):
        with pytest.raises(SystemExit) as excinfo:
            main(['--version'])
        assert excinfo.value.code == 0
        assert 'ismip7-scalars' in capsys.readouterr().out

    def test_region_is_required(self):
        with pytest.raises(SystemExit):
            main([])
