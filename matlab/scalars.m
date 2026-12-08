% Calculate scalar variables from ISMIP7 3D model output
% Heiko Goelzer 2026 (heig@norceresearch.no)

addpath('/nird/services/software/betzy/sw_rl9/software/MATLAB/2024a/toolbox/matlab/matlab_sci/netcdf'); % ncread/nccreate/ncwrite/ncwriteatt

% User settings — set any of these in the workspace before run() to override defaults
if ~exist('region',        'var'), region        = 'AIS';       end
% hist default is region-specific; set below after the switch
if ~exist('refyear',       'var'), refyear       = [];           end  % [] = last timestep of hist
if ~exist('outpath',       'var'), outpath       = '../Output';  end
if ~exist('histout',       'var'), histout       = -1;           end  % -1 = all hist timesteps
if ~exist('flg_mm',        'var'), flg_mm        = true;         end  % whole ice sheet integral
if ~exist('flg_bm',        'var'), flg_bm        = false;        end  % IMBIE3 basins
if ~exist('flg_base',      'var'), flg_base      = false;        end  % also slvafbase, slg20base

% Region-specific defaults
switch region
    case 'AIS'
        def_group     = 'ISMIP7'; def_model = 'SYNTH1';  def_exp = 'ssp585'; def_hist = 'historical';
        def_modelid   = 'm001';   def_esm   = 'CESM2-WACCM';
        def_forcingid = 'f001';   def_configid = 'C001'; def_exp_group = 'CORE';
    case 'GrIS'
        def_group     = 'ISMIP7'; def_model = 'SYNTH1';  def_exp = 'ctrl'; def_hist = 'historical';
        def_modelid   = 'm001';   def_esm   = 'CESM2-WACCM';
        def_forcingid = 'f001';   def_configid = 'C001'; def_exp_group = 'CORE';
    otherwise
        error('Unknown region: %s. Choose AIS or GrIS.', region);
end
if ~exist('group',         'var') || isempty(group),         group         = def_group;                end
if ~exist('model',         'var') || isempty(model),         model         = def_model;                end
if ~exist('exp',           'var') || isempty(exp),           exp           = def_exp;                  end
if ~exist('modelid',       'var') || isempty(modelid),       modelid       = def_modelid;              end
if ~exist('esm',           'var') || isempty(esm),           esm           = def_esm;                  end
if ~exist('forcingid',     'var') || isempty(forcingid),     forcingid     = def_forcingid;            end
if ~exist('configid',      'var') || isempty(configid),      configid      = def_configid;             end
if ~exist('exp_group',     'var') || isempty(exp_group),     exp_group     = configid_to_exp_group(configid); end
if ~exist('hist_configid', 'var') || isempty(hist_configid), hist_configid = configid; end
if ~exist('hist',          'var') || isempty(hist)
    % A run that is its own reference pairs with itself: the hist experiment
    % is the projection experiment itself, not 'historical'.
    if strcmp(hist_configid, configid) && ...
       any(strcmp(exp, {'historical', 'ocx'}))
        hist = exp;
    else
        hist = def_hist;
    end
end
if ~exist('hist_exp_group','var') || isempty(hist_exp_group), hist_exp_group = exp_group;             end
% ocx measures from the same point as the projections: the state stamped
% 2015-01-01, the end of nominal 2014 (its own last step is 2025).
if isempty(refyear) && strcmp(exp, 'ocx') && strcmp(hist_configid, configid)
    refyear = 2015;
end
if ~exist('datapath',      'var') || isempty(datapath),      datapath      = ['../Data/'   region];   end
if ~exist('modelpath',     'var') || isempty(modelpath),     modelpath     = ['../Models/' region];   end
if ~exist('params_path',   'var') || isempty(params_path),   params_path   = modelpath;                end

% Description for netcdf global attribute
file_description = 'ISMIP7 scalar output. Heiko Goelzer 2026, heig@norceresearch.no';

% Global attributes the compliance checker requires, copied from the input
% files, and the netCDF default fill value for single precision (the output
% dtype), written as _FillValue on the output variables.
req_global_attrs = {'group', 'model', 'contact_name', 'contact_email', 'crs'};
nc_fill_f4 = single(9.969209968386869e+36);

% Options
% A2020: seamless hist+exp cumulative (true, default) vs. relative to reference (false)
flg_A20_cumul = true;

% More output
verbose = false;

%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% File names

% Auto-detect resolution from model grid x-spacing
exppath_tmp = fullfile(modelpath, group, model, exp_group, configid);
lithk_tmp   = find_model_file(exppath_tmp, 'lithk', region, group, model, modelid, esm, forcingid, exp, configid);
x_tmp       = double(ncread(lithk_tmp, 'x'));
dx_km       = round(abs(x_tmp(2) - x_tmp(1)) / 1000);
res         = sprintf('%02d', dx_km);
fprintf('Auto-detected resolution: %s km\n', res);

switch region
    case 'AIS'
        af2input   = [datapath '/af2_AIS_'                            res '000m_v1.nc'];
        mminput    = [datapath '/maxmask1_AIS_'                       res '000m_v0.nc'];
        basininput = [datapath '/basins_regions_AIS_Rignot_extended_' res '000m_v1.nc'];
        gicinput   = [datapath '/iaf2_GIC_AIS_'                       res '000m_v0.nc'];
    case 'GrIS'
        af2input   = [datapath '/af2_GrIS_'                           res '000m_v1.nc'];
        mminput    = [datapath '/maxmask1_GrIS_'                      res '000m_v1.nc'];
        basininput = [datapath '/basins_GrIS_Mouginot_extended_'      res '000m_v1.nc'];
        gicinput   = [datapath '/iaf2_GIC_GrIS_'                      res '000m_v0.nc'];
end
ncpath  = fullfile(outpath, 'nc', region, group, model, exp_group, configid);
csvpath = fullfile(outpath, 'csv');

%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% Prepare generic data

% Defined ocean area
oarea = 3.625e14; % m2 (Gregory et al., 2019)

% Ice sheet mask
maxmask1 = double(ncread(mminput, 'maxmask1')); % (nx, ny)
sheet = maxmask1 * 0 + 1; % full grid
if ~flg_mm && ~flg_bm
    error(['flg_mm=false skips the whole ice sheet integral, which is the ' ...
           'only output flg_bm=false asks for; set flg_bm=true to get the ' ...
           'basins instead.']);
end
if flg_mm
    regions = struct('mm', sheet);
else
    % flg_mm=false: basins only.  Build an empty struct with no fields so the
    % region loops below simply skip the whole ice sheet.
    regions = struct();
end

% Basin masks
if flg_bm
    switch region
        case 'AIS'
            % IMBIE3 regions: 1=WAIS, 2=EAIS, 3=PINA
            regionid     = double(ncread(basininput, 'regions'));
            regions.wais = double(regionid == 1);
            regions.eais = double(regionid == 2);
            regions.pina = double(regionid == 3);
            % IMBIE3 basins 1-18
            basinid      = double(ncread(basininput, 'basins'));
            regions.r01  = double(basinid ==  1);
            regions.r02  = double(basinid ==  2);
            regions.r03  = double(basinid ==  3);
            regions.r04  = double(basinid ==  4);
            regions.r05  = double(basinid ==  5);
            regions.r06  = double(basinid ==  6);
            regions.r07  = double(basinid ==  7);
            regions.r08  = double(basinid ==  8);
            regions.r09  = double(basinid ==  9);
            regions.r10  = double(basinid == 10);
            regions.r11  = double(basinid == 11);
            regions.r12  = double(basinid == 12);
            regions.r13  = double(basinid == 13);
            regions.r14  = double(basinid == 14);
            regions.r15  = double(basinid == 15);
            regions.r16  = double(basinid == 16);
            regions.r17  = double(basinid == 17);
            regions.r18  = double(basinid == 18);
            if verbose
                sheettest = regions.wais + regions.eais + regions.pina;
                fprintf('sheet sum=%g  region sum=%g  nx*ny=%d\n', ...
                        sum(sheet(:)), sum(sheettest(:)), numel(sheet));
            end
        case 'GrIS'
            % IMBIE3 Mouginot basins: 1-NO 2-NE 3-CE 4-SE 5-SW 6-CW 7-NW
            basinid    = double(ncread(basininput, 'basins'));
            regions.no = double(basinid == 1);
            regions.ne = double(basinid == 2);
            regions.ce = double(basinid == 3);
            regions.se = double(basinid == 4);
            regions.sw = double(basinid == 5);
            regions.cw = double(basinid == 6);
            regions.nw = double(basinid == 7);
            if verbose
                sheettest = regions.no + regions.ne + regions.ce + regions.se + ...
                            regions.sw + regions.cw + regions.nw;
                fprintf('sheet sum=%g  basin sum=%g  nx*ny=%d\n', ...
                        sum(sheet(:)), sum(sheettest(:)), numel(sheet));
            end
    end
end

% Area factors
af2 = double(ncread(af2input, 'af2')); % (nx, ny)
% GIC mask: always loaded
iaf2GIC = double(ncread(gicinput, 'iaf2')); % (nx, ny)

%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% Prepare model output

exppath  = [modelpath '/' group '/' model '/' exp_group '/' configid];
histpath = [modelpath '/' group '/' model '/' hist_exp_group '/' hist_configid];

lithk_file = find_model_file(exppath, 'lithk', region, group, model, modelid, esm, forcingid, exp, configid);
lithk      = double(ncread(lithk_file, 'lithk')); % (nx, ny, nt)
time_model = double(ncread(lithk_file, 'time'));

% Time axis attributes needed for output
time_info      = ncinfo(lithk_file, 'time');
time_units     = '';
% long_name is not CF-mandatory; fall back like the Python load_geometry (#19)
time_long_name = 'time';
time_calendar  = '';
for i = 1:length(time_info.Attributes)
    switch time_info.Attributes(i).Name
        case 'units',     time_units     = time_info.Attributes(i).Value;
        case 'long_name', time_long_name = time_info.Attributes(i).Value;
        case 'calendar',  time_calendar  = time_info.Attributes(i).Value;
    end
end

topg = double(ncread(find_model_file(exppath, 'topg', region, group, model, modelid, esm, forcingid, exp, configid), 'topg')); % (nx, ny, nt)
% The base variants take the volume above flotation from the ice base; see get_vaf
if flg_base
    base = double(ncread(find_model_file(exppath, 'base', region, group, model, modelid, esm, forcingid, exp, configid), 'base'));
end

% Historical experiment
hist_lithk_file = find_model_file(histpath, 'lithk', region, group, model, modelid, esm, forcingid, hist, hist_configid);
lithk_hist_all  = double(ncread(hist_lithk_file, 'lithk'));
topg_hist_all   = double(ncread(find_model_file(histpath, 'topg', region, group, model, modelid, esm, forcingid, hist, hist_configid), 'topg'));
if flg_base
    base_hist_all = double(ncread(find_model_file(histpath, 'base', region, group, model, modelid, esm, forcingid, hist, hist_configid), 'base'));
end
time_hist       = double(ncread(hist_lithk_file, 'time'));
n_hist          = size(lithk_hist_all, 3);

% Number of hist timesteps to prepend to output
if strcmp(exp, hist)
    hist_n_out = 0;
elseif histout == 0
    hist_n_out = 0;
elseif histout == -1
    hist_n_out = n_hist;
else
    if histout > n_hist
        fprintf('Warning: histout %d exceeds hist length %d; using all %d timesteps\n', histout, n_hist, n_hist);
        hist_n_out = n_hist;
    else
        hist_n_out = histout;
    end
end
hist_start = n_hist - hist_n_out;  % 0-based start index into hist arrays

ref_in_exp  = false;
ref_idx_exp = [];
if ~isempty(refyear)
    [ref_idx, found] = find_year_idx_safe(hist_lithk_file, 'time', refyear);
    if ~found
        fprintf('Warning: refyear %d not found in hist experiment ''%s''; searching exp ''%s''\n', refyear, hist, exp);
        ref_in_exp = true;
        ref_idx    = n_hist;
    end
else
    ref_idx = n_hist;  % last timestep (1-based absolute index)
end
lithk_ref = lithk_hist_all(:,:,ref_idx);
topg_ref  = topg_hist_all(:,:,ref_idx);
if flg_base
    base_ref = base_hist_all(:,:,ref_idx);
end

% If refyear not found in hist, search exp
if ref_in_exp
    [ref_idx_exp, found] = find_year_idx_safe(lithk_file, 'time', refyear);
    if ~found
        error('refyear %d not found in hist experiment ''%s'' or exp ''%s''', refyear, hist, exp);
    end
    lithk_ref = lithk(:,:,ref_idx_exp);
    topg_ref  = topg(:,:,ref_idx_exp);
    if flg_base
        base_ref = base(:,:,ref_idx_exp);
    end
end

% Model density parameters
params_file = [params_path '/' group '/' model '/params.nc'];
if ~isfile(params_file)
    error(['Missing params.nc for %s/%s.\n  Expected: %s\n  Generate it with: ' ...
           'ismip7-scalars-set-params --region <region> --group %s --model %s'], ...
          group, model, params_file, group, model);
end
c.RHOI  = double(ncread(params_file, 'rhoi'));
c.RHOSW = double(ncread(params_file, 'rhow'));
c.RHOFW = double(ncread(params_file, 'rhof'));
c.AO    = oarea;

% Model masks (used for ST scalars iareagr/iareafl)
sftgif = double(ncread(find_model_file(exppath, 'sftgif', region, group, model, modelid, esm, forcingid, exp, configid), 'sftgif'));
sftgrf_file = find_model_file(exppath, 'sftgrf', region, group, model, modelid, esm, forcingid, exp, configid);
sftgrf = double(ncread(sftgrf_file, 'sftgrf'));
sftflf_file = find_model_file(exppath, 'sftflf', region, group, model, modelid, esm, forcingid, exp, configid);
sftflf = double(ncread(sftflf_file, 'sftflf'));

% Load hist mask fields needed for ST scalars (iareagr, iareafl)
sftgrf_hist = sftgrf;
sftflf_hist = sftflf;
if hist_n_out > 0 && ~strcmp(exp, hist)
    sftgrf_hist = double(ncread(find_model_file(histpath, 'sftgrf', region, group, model, modelid, esm, forcingid, hist, hist_configid), 'sftgrf'));
    sftflf_hist = double(ncread(find_model_file(histpath, 'sftflf', region, group, model, modelid, esm, forcingid, hist, hist_configid), 'sftflf'));
end

if verbose
    fprintf('# Generic\n');
    fprintf('af2:       %s\n', mat2str(size(af2)));
    fprintf('maxmask1:  %s\n', mat2str(size(maxmask1)));
    fprintf('iaf2GIC:   %s\n', mat2str(size(iaf2GIC)));
    fprintf('# Model\n');
    fprintf('lithk_ref: %s\n', mat2str(size(lithk_ref)));
    fprintf('topg_ref:  %s\n', mat2str(size(topg_ref)));
    fprintf('lithk:     %s\n', mat2str(size(lithk)));
    fprintf('topg:      %s\n', mat2str(size(topg)));
    fprintf('rhoi=%g  rhow=%g  rhof=%g\n', c.RHOI, c.RHOSW, c.RHOFW);
    fprintf('sftgif:    %s\n', mat2str(size(sftgif)));
    fprintf('sftgrf:    %s\n', mat2str(size(sftgrf)));
    fprintf('sftflf:    %s\n', mat2str(size(sftflf)));
end

%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% Ice sheet and basin wide integrals

regionNames = fieldnames(regions);
nt = size(lithk, 3);

%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% Pre-compute shared time axis and file stem (same for all regions)

if hist_n_out > 0
    time_out = [time_hist(hist_start+1 : end); time_model(:)];
else
    time_out = time_model(:);
end
nominal_yrs = decode_years(time_out, time_units) - 1;
year_start  = nominal_yrs(1);
year_end    = nominal_yrs(end);
file_stem   = sprintf('%s_%s_%s_%s_%s_%s_%s_%s_%d-%d', ...
                      region, group, model, modelid, esm, forcingid, ...
                      exp, configid, year_start, year_end);

%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% SLC integrals — two passes: without GIC masking and with (-gic suffix)

gic_masks   = {ones(size(iaf2GIC)), iaf2GIC};
gic_suffixes = {'', '-gic'};

% The run-level CSV holds every SLC method, GIC variant and selected mask,
% so its rows are collected here and written once, after the loops.
csv_rows = {};

% The mask selection is part of the CSV filename: a default run and a
% basins-only run of the same experiment would otherwise collide.
if flg_mm && flg_bm
    mask_descriptor = 'mm-basins';
elseif flg_mm
    mask_descriptor = 'mm';
else
    mask_descriptor = 'basins';
end

for igic = 1:2
    gic_mask   = gic_masks{igic};
    gic_suffix = gic_suffixes{igic};

    % Reference state for this GIC mode
    H0 = lithk_ref .* maxmask1 .* gic_mask;
    B0 = topg_ref;
    if flg_base
        Z0 = base_ref;
    end
    % TODO clarify if S0=0 is correct for all models
    S0 = topg_ref * 0.0; % sea level fixed at 0

    for ireg = 1:length(regionNames)
        regionName_raw = regionNames{ireg};
        region_mask    = regions.(regionName_raw);

        % Display name: mm → ais/gris, others unchanged
        if strcmp(regionName_raw, 'mm')
            dispName = lower(region);
        else
            dispName = regionName_raw;
        end
        regionName = [dispName gic_suffix];
        fprintf('%s\n', regionName);

        % Area weighting and basin masking
        A = region_mask .* af2 .* (str2double(res) * 1000.0)^2;

        sl_VAF = zeros(nt, 1);
        sl_G20 = zeros(nt, 1);
        sl_A20 = zeros(nt, 1);
        sl_VAFb = zeros(nt, 1);
        sl_G20b = zeros(nt, 1);
        VAF_hist = [];
        G20_hist = [];
        A20_hist = [];
        VAFb_hist = [];
        G20b_hist = [];

        % ---- Hist portion (VAF, G2020, and non-cumulative A2020) ----
        if hist_n_out > 0
            VAF_hist = zeros(hist_n_out, 1);
            G20_hist = zeros(hist_n_out, 1);
            VAFb_hist = zeros(hist_n_out * flg_base, 1);
            G20b_hist = zeros(hist_n_out * flg_base, 1);
            for n = 1:hist_n_out
                H              = lithk_hist_all(:,:, hist_start + n) .* maxmask1 .* gic_mask;
                B              = topg_hist_all(:,:,  hist_start + n);
                VAF_hist(n)    = get_slc_vaf(H0, H, B0, B, S0, S0, A, c);
                G20_hist(n)    = get_slc_G2020(H0, H, B0, B, B0, B, A, c);
                if flg_base
                    Z            = base_hist_all(:,:, hist_start + n);
                    VAFb_hist(n) = get_slc_vaf(H0, H, Z0, Z, S0, S0, A, c);
                    G20b_hist(n) = get_slc_G2020(H0, H, B0, B, Z0, Z, A, c);
                end
            end
            if ~flg_A20_cumul
                A20_hist = zeros(hist_n_out, 1);
                for n = 1:hist_n_out
                    H           = lithk_hist_all(:,:, hist_start + n) .* maxmask1 .* gic_mask;
                    B           = topg_hist_all(:,:,  hist_start + n);
                    A20_hist(n) = get_slc_A2020(H0, H, B0, B, S0, S0, A, c);
                end
            end
        end

        % ---- VAF and G2020 (always relative to reference state) ----
        for n = 1:nt
            H         = lithk(:,:,n) .* maxmask1 .* gic_mask;
            B         = topg(:,:,n);
            sl_VAF(n) = get_slc_vaf(H0, H, B0, B, S0, S0, A, c);
            sl_G20(n) = get_slc_G2020(H0, H, B0, B, B0, B, A, c);
            if flg_base
                Z          = base(:,:,n);
                sl_VAFb(n) = get_slc_vaf(H0, H, Z0, Z, S0, S0, A, c);
                sl_G20b(n) = get_slc_G2020(H0, H, B0, B, Z0, Z, A, c);
            end
        end

        % ---- A2020 (method-dependent) ----
        if ~flg_A20_cumul
            % Relative to reference state at every timestep
            for n = 1:nt
                H         = lithk(:,:,n) .* maxmask1 .* gic_mask;
                B         = topg(:,:,n);
                sl_A20(n) = get_slc_A2020(H0, H, B0, B, S0, S0, A, c);
            end
        else
            % Seamless hist+exp cumulative, offset to zero at t_ref
            if strcmp(exp, hist)
                lh   = lithk;
                th   = topg;
                n_lh = nt;
            else
                lh   = lithk_hist_all;
                th   = topg_hist_all;
                n_lh = n_hist;
            end
            % Hist pre-pass: cumulate from hist[0] forward
            H_prev     = lh(:,:,1) .* maxmask1 .* gic_mask;
            B_prev     = th(:,:,1);
            acc        = 0.0;
            hist_cumul = zeros(n_lh, 1);
            for n_h = 2:n_lh
                H_h             = lh(:,:,n_h) .* maxmask1 .* gic_mask;
                B_h             = th(:,:,n_h);
                acc             = acc + get_slc_A2020(H_prev, H_h, B_prev, B_h, S0, S0, A, c);
                hist_cumul(n_h) = acc;
                H_prev          = H_h;
                B_prev          = B_h;
            end
            offset = hist_cumul(ref_idx);
            if strcmp(exp, hist)
                sl_A20 = hist_cumul - offset;
            else
                raw_exp = zeros(nt, 1);
                for n = 1:nt
                    H          = lithk(:,:,n) .* maxmask1 .* gic_mask;
                    B          = topg(:,:,n);
                    acc        = acc + get_slc_A2020(H_prev, H, B_prev, B, S0, S0, A, c);
                    raw_exp(n) = acc;
                    H_prev     = H;
                    B_prev     = B;
                end
                if ref_in_exp
                    offset = raw_exp(ref_idx_exp);
                end
                sl_A20 = raw_exp - offset;
                if hist_n_out > 0
                    A20_hist = hist_cumul(hist_start+1 : end) - offset;
                end
            end
        end

        % Concatenate hist + exp arrays
        sl_VAF = [VAF_hist; sl_VAF];
        sl_G20 = [G20_hist; sl_G20];
        sl_A20 = [A20_hist; sl_A20];
        sl_VAFb = [VAFb_hist; sl_VAFb];
        sl_G20b = [G20b_hist; sl_G20b];

        if verbose
            disp(sl_VAF');
            disp(sl_G20');
            disp(sl_A20');
        end

        %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
        % Write SLC NetCDF output — one file per SLC method

        nc_vars = { ...
            'slvaf', 'Sea level contribution based on Vaf',   sl_VAF; ...
            'slg20', 'Sea level contribution based on G2020', sl_G20; ...
            'sla20', 'Sea level contribution based on A2020', sl_A20; ...
        };
        if flg_base
            nc_vars = [nc_vars; { ...
                'slvafbase', 'Sea level contribution based on Vaf, from the ice base',   sl_VAFb; ...
                'slg20base', 'Sea level contribution based on G2020, from the ice base', sl_G20b; ...
            }];
        end
        for iv = 1:size(nc_vars, 1)
            varname   = nc_vars{iv,1};
            long_name = nc_vars{iv,2};
            sl_data   = nc_vars{iv,3};
            if ~exist(ncpath, 'dir'), mkdir(ncpath); end
            if strcmp(regionName_raw, 'mm') && ~flg_bm
                scfile = fullfile(ncpath, [varname gic_suffix '_' file_stem '.nc']);
            else
                scfile = fullfile(ncpath, [varname gic_suffix '_' dispName '_' file_stem '.nc']);
            end
            if exist(scfile, 'file'), delete(scfile); end
            nccreate(scfile, 'time',   'Dimensions', {'time', Inf}, 'Format', 'netcdf4', 'Datatype', 'single', 'FillValue', nc_fill_f4);
            nccreate(scfile, varname,  'Dimensions', {'time', Inf}, 'Datatype', 'single', 'FillValue', nc_fill_f4);
            ncwrite(scfile,  'time',   time_out(:));
            ncwrite(scfile,  varname,  sl_data(:));
            ncwriteatt(scfile, '/',      'description', file_description);
            write_req_global_attrs(scfile, lithk_tmp, req_global_attrs);
            ncwriteatt(scfile, 'time',   'units',        time_units);
            ncwriteatt(scfile, 'time',   'long_name',    time_long_name);
            ncwriteatt(scfile, 'time',   'calendar',     time_calendar);
            ncwriteatt(scfile, varname,  'long_name',    long_name);
            ncwriteatt(scfile, varname,  'units',        'm');
            fprintf('Created file %s\n', scfile);
        end

        %%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
        % Collect SLC CSV rows — written once per run, after the loops

        csv_vars = { ...
            'slvaf', sl_VAF; ...
            'slg20', sl_G20; ...
            'sla20', sl_A20; ...
        };
        if flg_base
            csv_vars = [csv_vars; {'slvafbase', sl_VAFb; 'slg20base', sl_G20b}];
        end
        for iv = 1:size(csv_vars, 1)
            varname  = csv_vars{iv,1};
            sl_data  = csv_vars{iv,2};
            csv_rows{end+1} = {[varname gic_suffix], dispName, nominal_yrs, sl_data(:)};
        end
    end % region loop
end % GIC mode loop

%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% Write the run-level SLC CSV — one file, one row per scalar and mask

if ~isempty(csv_rows)
    if ~exist(csvpath, 'dir'), mkdir(csvpath); end
    meta_keys = {'ice_source','region','scalar','group','model','model_variant','scenario','GCM','forcingid','configid'};
    csv_years = 1850:2300;
    out_of_range = nominal_yrs(nominal_yrs < csv_years(1) | nominal_yrs > csv_years(end));
    if ~isempty(out_of_range)
        fprintf('Warning: %d year(s) outside CSV window %d-%d will be dropped.\n', ...
                numel(out_of_range), csv_years(1), csv_years(end));
    end

    csvfile = fullfile(csvpath, ['sl_' file_stem '_' mask_descriptor '.csv']);
    fid     = fopen(csvfile, 'w');
    % Header
    fprintf(fid, '%s', strjoin([meta_keys, arrayfun(@(y) sprintf('y%d',y), csv_years, 'UniformOutput', false)], ','));
    fprintf(fid, '\n');
    for ir = 1:length(csv_rows)
        scalar_name = csv_rows{ir}{1};
        region_name = csv_rows{ir}{2};
        row_yrs     = csv_rows{ir}{3};
        row_data    = csv_rows{ir}{4};
        meta_vals   = {region, region_name, scalar_name, group, model, modelid, exp, esm, forcingid, configid};
        % Data row — metadata
        for k = 1:length(meta_vals)
            fprintf(fid, '%s,', meta_vals{k});
        end
        % Annual values
        year_map = containers.Map(row_yrs, num2cell(row_data));
        for iy = 1:length(csv_years)
            y = csv_years(iy);
            if isKey(year_map, y)
                val = year_map(y);
                if iy < length(csv_years)
                    fprintf(fid, '%.10g,', val);
                else
                    fprintf(fid, '%.10g', val);
                end
            else
                if iy < length(csv_years)
                    fprintf(fid, 'NA,');
                else
                    fprintf(fid, 'NA');
                end
            end
        end
        fprintf(fid, '\n');
    end
    fclose(fid);
    fprintf('Created file %s\n', csvfile);
end


%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% ST scalar variables (no GIC masking, plain display name)

for ireg = 1:length(regionNames)
    regionName_raw = regionNames{ireg};
    region_mask    = regions.(regionName_raw);
    if strcmp(regionName_raw, 'mm')
        regionName = lower(region);
    else
        regionName = regionName_raw;
    end

    A = region_mask .* af2 .* (str2double(res) * 1000.0)^2;

    lim_hist    = zeros(hist_n_out, 1);
    limnsw_hist = zeros(hist_n_out, 1);
    iareagr_hist = zeros(hist_n_out, 1);
    iareafl_hist = zeros(hist_n_out, 1);

    if hist_n_out > 0
        for n = 1:hist_n_out
            H  = lithk_hist_all(:,:, hist_start + n) .* maxmask1;
            B  = topg_hist_all(:,:,  hist_start + n);
            hf = max(-B, 0) * c.RHOSW / c.RHOI;
            lim_hist(n)     = sum(H .* A, 'all') * c.RHOI;
            limnsw_hist(n)  = sum(max(H - hf, 0) .* A, 'all') * c.RHOI;
            iareagr_hist(n) = sum(sftgrf_hist(:,:, hist_start + n) .* A, 'all');
            iareafl_hist(n) = sum(sftflf_hist(:,:, hist_start + n) .* A, 'all');
        end
    end

    lim_list    = zeros(nt, 1);
    limnsw_list = zeros(nt, 1);
    iareagr_list = zeros(nt, 1);
    iareafl_list = zeros(nt, 1);
    for n = 1:nt
        H  = lithk(:,:,n) .* maxmask1;
        B  = topg(:,:,n);
        hf = max(-B, 0) * c.RHOSW / c.RHOI;
        lim_list(n)     = sum(H .* A, 'all') * c.RHOI;
        limnsw_list(n)  = sum(max(H - hf, 0) .* A, 'all') * c.RHOI;
        iareagr_list(n) = sum(sftgrf(:,:,n) .* A, 'all');
        iareafl_list(n) = sum(sftflf(:,:,n) .* A, 'all');
    end

    % standard_name, units and long_name are the ISMIP7 data request's, which
    % the Python implementation reads from the installed isschecker package
    % (ISMIP7_variable_request.csv).  MATLAB cannot, so they are restated here;
    % if the data request changes one, change it here too.
    st_vars = { ...
        'lim',     'land_ice_mass',                          'Total ice mass',      'kg',  lim_hist,     lim_list; ...
        'limnsw',  'land_ice_mass_not_displacing_sea_water', 'Mass above floatation', 'kg', limnsw_hist, limnsw_list; ...
        'iareagr', 'grounded_ice_sheet_area',                'Grounded ice area',   'm^2', iareagr_hist, iareagr_list; ...
        'iareafl', 'floating_ice_shelf_area',                'Floating ice area',   'm^2', iareafl_hist, iareafl_list; ...
    };
    for iv = 1:size(st_vars, 1)
        varname       = st_vars{iv,1};
        standard_name = st_vars{iv,2};
        long_name     = st_vars{iv,3};
        units         = st_vars{iv,4};
        hist_vals     = st_vars{iv,5};
        exp_vals      = st_vars{iv,6};
        data_out  = [hist_vals; exp_vals];
        if ~exist(ncpath, 'dir'), mkdir(ncpath); end
        if strcmp(regionName_raw, 'mm') && ~flg_bm
            scfile = fullfile(ncpath, [varname '_' file_stem '.nc']);
        else
            scfile = fullfile(ncpath, [varname '_' regionName '_' file_stem '.nc']);
        end
        if exist(scfile, 'file'), delete(scfile); end
        nccreate(scfile, 'time',   'Dimensions', {'time', Inf}, 'Format', 'netcdf4', 'Datatype', 'single', 'FillValue', nc_fill_f4);
        nccreate(scfile, varname,  'Dimensions', {'time', Inf}, 'Datatype', 'single', 'FillValue', nc_fill_f4);
        ncwrite(scfile,  'time',   time_out(:));
        ncwrite(scfile,  varname,  data_out(:));
        ncwriteatt(scfile, '/',      'description', file_description);
        if strcmp(varname, 'iareagr')
            write_req_global_attrs(scfile, sftgrf_file, req_global_attrs);
        elseif strcmp(varname, 'iareafl')
            write_req_global_attrs(scfile, sftflf_file, req_global_attrs);
        else
            write_req_global_attrs(scfile, lithk_tmp, req_global_attrs);
        end
        ncwriteatt(scfile, 'time',   'units',        time_units);
        ncwriteatt(scfile, 'time',   'long_name',    time_long_name);
        ncwriteatt(scfile, 'time',   'calendar',     time_calendar);
        ncwriteatt(scfile, varname,  'long_name',    long_name);
        ncwriteatt(scfile, varname,  'units',        units);
        if ~isempty(standard_name)
            ncwriteatt(scfile, varname, 'standard_name', standard_name);
        end
        fprintf('Created file %s\n', scfile);
    end
end % ST region loop


%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% FL scalar variables (no GIC masking)

% As for the ST scalars above, the metadata is the ISMIP7 data request's.
% The data request gives no standard_name for the last two, so none is
% written -- an empty string here means the attribute is left off.
fl_scalar_specs = { ...
    'tendacabf',       'acabf',       'tendency_of_land_ice_mass_due_to_surface_mass_balance',  'Total SMB flux',                      'kg s-1'; ...
    'tendlibmassbfgr', 'libmassbfgr', 'tendency_of_land_ice_mass_due_to_basal_mass_balance',    'Total BMB flux beneath grounded ice', 'kg s-1'; ...
    'tendlibmassbffl', 'libmassbffl', 'tendency_of_land_ice_mass_due_to_basal_mass_balance',    'Total BMB flux beneath floating ice', 'kg s-1'; ...
    'tendlicalvf',     'licalvf',     'tendency_of_land_ice_mass_due_to_calving',               'Total calving flux',                  'kg s-1'; ...
    'tendlifmassbf',   'lifmassbf',   '',                                                       'Total ice front melting flux',        'kg s-1'; ...
    'tendligroundf',   'ligroundf',   '',                                                       'Total grounding line flux',           'kg s-1'; ...
};
skipped_fl = {};

for ifl = 1:size(fl_scalar_specs, 1)
    tendvarname   = fl_scalar_specs{ifl,1};
    input_var     = fl_scalar_specs{ifl,2};
    standard_name = fl_scalar_specs{ifl,3};
    long_name     = fl_scalar_specs{ifl,4};
    units         = fl_scalar_specs{ifl,5};

    % Find exp FL file; skip variable if not found
    try
        fl_exp_file = find_model_file(exppath, input_var, region, group, model, modelid, esm, forcingid, exp, configid);
    catch
        skipped_fl{end+1} = tendvarname; %#ok<AGROW>
        continue
    end

    % Load exp FL data + time axis
    fl_exp      = double(ncread(fl_exp_file, input_var));  % (nx, ny, nt_fl)
    fl_exp(isnan(fl_exp)) = 0;
    fl_tv_info  = ncinfo(fl_exp_file, 'time');
    fl_time_exp = double(ncread(fl_exp_file, 'time'));
    fl_time_units     = '';
    fl_time_long_name = 'time';   % see the exp time axis above (#19)
    fl_time_calendar  = '';
    for k = 1:length(fl_tv_info.Attributes)
        switch fl_tv_info.Attributes(k).Name
            case 'units',     fl_time_units     = fl_tv_info.Attributes(k).Value;
            case 'long_name', fl_time_long_name = fl_tv_info.Attributes(k).Value;
            case 'calendar',  fl_time_calendar  = fl_tv_info.Attributes(k).Value;
        end
    end
    fl_bounds_exp = read_time_bounds(fl_exp_file, fl_tv_info, numel(fl_time_exp));

    % Optionally load hist FL data
    fl_hist        = [];
    fl_time_hist   = [];
    fl_bounds_hist = [];
    if hist_n_out > 0 && ~strcmp(exp, hist)
        try
            fl_hist_file = find_model_file(histpath, input_var, region, group, model, modelid, esm, forcingid, hist, hist_configid);
            fl_hist      = double(ncread(fl_hist_file, input_var));
            fl_hist(isnan(fl_hist)) = 0;
            htv_info = ncinfo(fl_hist_file, 'time');
            h_time   = double(ncread(fl_hist_file, 'time'));
            h_units  = get_nc_attr(htv_info, 'units', '');
            h_cal    = get_nc_attr(htv_info, 'calendar', '');
            % Re-express hist times and bounds on the projection axis when
            % the two runs do not share a time encoding.
            fl_time_hist = hist_times_on_exp_axis(h_time, h_units, h_cal, ...
                                                  fl_time_units, fl_time_calendar);
            fl_bounds_hist = read_time_bounds(fl_hist_file, htv_info, numel(h_time));
            if ~isempty(fl_bounds_hist)
                fl_bounds_hist = hist_times_on_exp_axis(fl_bounds_hist, ...
                                                        h_units, h_cal, ...
                                                        fl_time_units, fl_time_calendar);
            end
        catch
            % hist FL file missing; output exp period only
        end
    end

    % Build FL time axis (same histout logic as ST, clamped to FL file length)
    n_fl_hist = numel(fl_time_hist);
    if ~isempty(fl_hist) && hist_n_out > 0
        if histout == -1
            fl_n_out = n_fl_hist;
        else
            fl_n_out = min(hist_n_out, n_fl_hist);
            if fl_n_out < hist_n_out
                fprintf('Warning: FL hist file for %s has %d steps; requested %d via histout — using %d\n', ...
                        tendvarname, n_fl_hist, hist_n_out, fl_n_out);
            end
        end
        fl_hist_start = n_fl_hist - fl_n_out;
        fl_time_out_fl = [fl_time_hist(fl_hist_start+1 : end); fl_time_exp(:)];
        if ~isempty(fl_bounds_exp) && ~isempty(fl_bounds_hist)
            fl_bounds = [fl_bounds_hist(fl_hist_start+1 : end, :); fl_bounds_exp];
        else
            fl_bounds = [];
        end
    else
        fl_hist_start = n_fl_hist;
        fl_time_out_fl = fl_time_exp(:);
        fl_bounds = fl_bounds_exp;
    end

    % FL nominal year: Jul 1 of year N → year N (no -1 offset unlike ST)
    fl_yrs = decode_years(fl_time_out_fl, fl_time_units);
    fl_y0  = fl_yrs(1);
    fl_y1  = fl_yrs(end);
    fl_file_stem = sprintf('%s_%s_%s_%s_%s_%s_%s_%s_%d-%d', ...
                           region, group, model, modelid, esm, forcingid, ...
                           exp, configid, fl_y0, fl_y1);

    weight_base = af2 .* (str2double(res) * 1000.0)^2;

    for ireg = 1:length(regionNames)
        regionName_raw = regionNames{ireg};
        region_mask    = regions.(regionName_raw);
        if strcmp(regionName_raw, 'mm')
            regionName = lower(region);
        else
            regionName = regionName_raw;
        end

        W = region_mask .* weight_base;
        % einsum 'nyx,yx->n' equivalent: sum over spatial dims
        nt_fl_exp = size(fl_exp, 3);
        exp_integral = zeros(nt_fl_exp, 1);
        for n = 1:nt_fl_exp
            exp_integral(n) = sum(fl_exp(:,:,n) .* W, 'all');
        end

        if ~isempty(fl_hist) && hist_n_out > 0
            n_fl_out = size(fl_hist, 3) - fl_hist_start;
            hist_integral = zeros(n_fl_out, 1);
            for n = 1:n_fl_out
                hist_integral(n) = sum(fl_hist(:,:, fl_hist_start + n) .* W, 'all');
            end
            fl_integral = [hist_integral; exp_integral];
        else
            fl_integral = exp_integral;
        end

        if ~exist(ncpath, 'dir'), mkdir(ncpath); end
        if strcmp(regionName_raw, 'mm') && ~flg_bm
            scfile = fullfile(ncpath, [tendvarname '_' fl_file_stem '.nc']);
        else
            scfile = fullfile(ncpath, [tendvarname '_' regionName '_' fl_file_stem '.nc']);
        end
        if exist(scfile, 'file'), delete(scfile); end
        nccreate(scfile, 'time',        'Dimensions', {'time', Inf}, 'Format', 'netcdf4', 'Datatype', 'single', 'FillValue', nc_fill_f4);
        nccreate(scfile, tendvarname,   'Dimensions', {'time', Inf}, 'Datatype', 'single', 'FillValue', nc_fill_f4);
        ncwrite(scfile,  'time',        fl_time_out_fl(:));
        ncwrite(scfile,  tendvarname,   fl_integral(:));
        if ~isempty(fl_bounds)
            nccreate(scfile, 'time_bounds', 'Dimensions', {'nv', 2, 'time', Inf}, ...
                     'Datatype', 'single', 'FillValue', nc_fill_f4);
            ncwrite(scfile, 'time_bounds', fl_bounds.');
            ncwriteatt(scfile, 'time', 'bounds', 'time_bounds');
            ncwriteatt(scfile, 'time_bounds', 'units', fl_time_units);
        end
        ncwriteatt(scfile, '/',           'description', file_description);
        write_req_global_attrs(scfile, fl_exp_file, req_global_attrs);
        ncwriteatt(scfile, 'time',        'units',        fl_time_units);
        ncwriteatt(scfile, 'time',        'long_name',    fl_time_long_name);
        ncwriteatt(scfile, 'time',        'calendar',     fl_time_calendar);
        ncwriteatt(scfile, tendvarname,   'long_name',    long_name);
        ncwriteatt(scfile, tendvarname,   'units',        units);
        if ~isempty(standard_name)
            ncwriteatt(scfile, tendvarname, 'standard_name', standard_name);
        end
        fprintf('Created file %s\n', scfile);
    end
end % FL variable loop

if ~isempty(skipped_fl)
    fprintf('\nSkipped FL scalars (input files not found):\n');
    for k = 1:length(skipped_fl)
        fprintf('  %s\n', skipped_fl{k});
    end
end


%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% Local functions — year decoding

function val = get_nc_attr(info, name, default)
% The value of one attribute of a variable (or file), or a default.
    val = default;
    idx = find(strcmp({info.Attributes.Name}, name), 1);
    if ~isempty(idx)
        val = info.Attributes(idx).Value;
    end
end

function write_req_global_attrs(scfile, infile, req_attrs)
% Copy the compliance checker's required global attributes from the input
% file the scalar was computed from.  A missing attribute is warned about
% once per input file and attribute, then simply not written; the checker
% will flag its absence.
    persistent warned
    if isempty(warned)
        warned = containers.Map('KeyType', 'char', 'ValueType', 'logical');
    end
    for ga = req_attrs
        try
            ncwriteatt(scfile, '/', ga{1}, ncreadatt(infile, '/', ga{1}));
        catch
            key = sprintf('%s|%s', infile, ga{1});
            if ~isKey(warned, key)
                warned(key) = true;
                fprintf('Warning: input file %s is missing global attribute %s\n', infile, ga{1});
            end
        end
    end
end

function tb = read_time_bounds(ncfile, tv_info, ntime)
% The time bounds a file carries for its time variable, as (ntime, 2).
% The bounds variable's name comes from the file's bounds attribute rather
% than being assumed, and either dimension order -- (time, nv) or (nv, time)
% -- is accepted.  A missing or malformed bounds array returns empty: the
% output is then written without bounds, which the compliance checker will
% flag on its own.
    tb = [];
    bname = get_nc_attr(tv_info, 'bounds', '');
    if isempty(bname)
        fprintf('Warning: no time bounds in %s; output will lack them\n', ncfile);
        return;
    end
    try
        binfo = ncinfo(ncfile, bname);
        data = double(ncread(ncfile, bname));
    catch
        fprintf('Warning: time bounds variable %s not readable in %s; output will lack bounds\n', bname, ncfile);
        return;
    end
    if any(isnan(data(:)))
        % Missing (fill-value) cells count as no bounds at all, like the
        % Python side treats masked cells.
        fprintf('Warning: time bounds in %s have missing values; output will lack bounds\n', ncfile);
        return;
    end
    time_dim = tv_info.Dimensions(1).Name;
    dimnames = {binfo.Dimensions.Name};
    if numel(dimnames) == 2 && strcmp(dimnames{1}, time_dim) ...
            && size(data, 1) == ntime && size(data, 2) == 2
        tb = data;
    elseif numel(dimnames) == 2 && strcmp(dimnames{2}, time_dim) ...
            && size(data, 1) == 2 && size(data, 2) == ntime
        tb = data.';
    else
        fprintf('Warning: time bounds in %s have shape [%d %d], expected [%d 2]; output will lack bounds\n', ncfile, size(data, 1), size(data, 2), ntime);
    end
end

function t_out = hist_times_on_exp_axis(t_hist, hist_units, hist_calendar, exp_units, exp_calendar)
% Re-express historical times in the projection file's time units.
% The two runs are written independently and need not share a time origin;
% concatenating raw numeric values would misplace the historical part.
    if strcmp(hist_units, exp_units) && strcmp(hist_calendar, exp_calendar)
        t_out = t_hist;
        return;
    end
    dt = time_to_datetime(t_hist, hist_units);
    t_out = datetime_to_units(dt, exp_units);
end

function dt = time_to_datetime(t, units)
% Decode a time vector (any shape) to MATLAB datetime, calendar-aware.
    if contains(units, 'day')
        dt = parse_time_origin(units) + days(t);
    elseif contains(units, 'year')
        dt = parse_time_origin(units) + years(t);
    else
        error('Unsupported time unit: %s', units);
    end
end

function d = datetime_to_units(dt, units)
% Encode a datetime (any shape) as numeric values in the given time units.
    if contains(units, 'day')
        d = days(dt - parse_time_origin(units));
    elseif contains(units, 'year')
        d = years(dt - parse_time_origin(units));
    else
        error('Unsupported time unit: %s', units);
    end
end

function origin = parse_time_origin(units)
% The datetime origin a UDUNITS-style "since" string refers to.
    tok = regexp(units, 'since\s+(\d{4})-(\d{2})-(\d{2})', 'tokens');
    if ~isempty(tok)
        origin = datetime(str2double(tok{1}{1}), str2double(tok{1}{2}), str2double(tok{1}{3}));
    else
        tok = regexp(units, 'since\s+(\d{4})', 'tokens');
        if isempty(tok)
            error('Cannot parse origin from time units: %s', units);
        end
        origin = datetime(str2double(tok{1}{1}), 1, 1);
    end
end

function yrs = decode_years(t, units)
% Decode a time vector to calendar years using MATLAB datetime (calendar-aware).
    tok = regexp(units, 'since\s+(\d{4})-(\d{2})-(\d{2})', 'tokens');
    if ~isempty(tok)
        origin = datetime(str2double(tok{1}{1}), str2double(tok{1}{2}), str2double(tok{1}{3}));
    else
        tok = regexp(units, 'since\s+(\d{4})', 'tokens');
        if isempty(tok)
            error('Cannot parse origin from time units: %s', units);
        end
        origin = datetime(str2double(tok{1}{1}), 1, 1);
    end
    if contains(units, 'day')
        dt = origin + days(t);
    elseif contains(units, 'year')
        dt = origin + years(t);
    else
        error('Unsupported time unit: %s', units);
    end
    yrs = year(dt);
end


%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% Local functions — file discovery

function eg = configid_to_exp_group(cid)
% Default exp_group directory from the configid prefix (C->CORE, E->ESM, P->PPE).
    m = containers.Map({'C','E','P'}, {'CORE','ESM','PPE'});
    key = upper(cid(1));
    if isKey(m, key)
        eg = m(key);
    else
        eg = 'CORE';
    end
end

function fpath = find_model_file(dirpath, var, region, group, model, modelid, esm, forcingid, experiment, configid)
% Find new-format ISMIP7 file by glob, ignoring the timerange field.
    pattern = fullfile(dirpath, [var '_' region '_' group '_' model '_' modelid '_' esm '_' forcingid '_' experiment '_' configid '_*.nc']);
    d = dir(pattern);
    if isempty(d)
        error('No file found:\n  %s', pattern);
    end
    if length(d) > 1
        error('Multiple files match for %s — cannot disambiguate:\n  %s', var, pattern);
    end
    fpath = fullfile(d(1).folder, d(1).name);
end


%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%%
% Local functions — SLC methods
% Translated from slc/slc_vaf.py, slc/slc_G2020.py, slc/slc_A2020.py

% ---- VAF (Volume Above Flotation, ISMIP6 method) ----

function vol = get_vaf(H, B, S, A, c)
% Volume above flotation; B and S in absolute reference frame.  The base
% variants pass the ice base as B: see get_vaf in slc/slc_vaf.py for why.
    hf   = max(S - B, 0.0) * c.RHOSW / c.RHOI;
    hall = max(H - hf, 0.0);
    vol  = sum(hall .* A, 'all');
end

function slc = get_slc_vaf(H0, H, B0, B, S0, S, A, c)
% SLC using VAF method — freshwater conversion (ISMIP6)
    sle_ref = get_vaf(H0, B0, S0, A, c) / c.AO * c.RHOI / c.RHOFW;
    sle     = get_vaf(H,  B,  S,  A, c) / c.AO * c.RHOI / c.RHOFW;
    slc     = -(sle - sle_ref);
end


% ---- Goelzer et al. 2020 (G2020) ----
% https://doi.org/10.5194/tc-14-833-2020

function vol = get_vaf_G2020(H, B, A, c)
% eq. 1/13
    hf   = min(B, 0.0) * c.RHOSW / c.RHOI;
    hall = max(H + hf, 0.0);
    vol  = sum(hall .* A, 'all');
end

function vol = get_vpov_G2020(B, A)
% eq. 8/14 — potential ocean volume
    vol = sum(max(-B, 0.0) .* A, 'all');
end

function vol = get_vden_G2020(H, A, c)
% eq. 10 — density correction
    vol = sum(H .* (c.RHOI/c.RHOFW - c.RHOI/c.RHOSW) .* A, 'all');
end

function slc = get_slc_G2020(H0, H, B0, B, Z0, Z, A, c)
% eq. 12/15 — total SLC combining three components.  The above-flotation
% term takes Z, which is the bed B except in the base variants, where it is the
% ice base; the potential ocean volume always takes the bed.
    slc_af  = -(get_vaf_G2020(H,  Z,  A, c) - get_vaf_G2020(H0, Z0, A, c)) / c.AO * c.RHOI/c.RHOSW;
    slc_pov = -(get_vpov_G2020(B,  A)        - get_vpov_G2020(B0, A))        / c.AO;
    slc_den = -(get_vden_G2020(H,  A, c)     - get_vden_G2020(H0, A, c))     / c.AO;
    slc = slc_af + slc_pov + slc_den;
end


% ---- Adhikari et al. 2020 (A2020) ----
% https://doi.org/10.5194/tc-14-2819-2020

function [I, L, G] = get_masks_A2020(H, B, S, c)
% Binary masks: I=ice cover, L=land/grounded, G=grounded ice
    % eq. 1
    F = H - c.RHOSW/c.RHOI * (S - B);
    % eq. 5: O = ocean/floating
    O = zeros(size(H));
    O(F < 0) = 1;
    % text after eq. 5: L = land/grounded
    L = 1 - O;
    % eq. 6: I = ice
    I = zeros(size(H));
    I(H > 0) = 1;
    % text after eq. 6: G = grounded ice
    G = I .* L;
end

function slc = get_slc_A2020(H0, H, B0, B, S0, S, A, c)
% SLC in absolute reference frame with grounding-line migration tracking
    [~, L0, G0] = get_masks_A2020(H0, B0, S0, c);
    [~, L,  G ] = get_masks_A2020(H,  B,  S,  c);

    % eq. 7
    Hn  = c.RHOSW/c.RHOI * max(S  - B,  0);
    Hn0 = c.RHOSW/c.RHOI * max(S0 - B0, 0);
    % eq. 8
    HF  = G  .* (H  - Hn);
    HF0 = G0 .* (H0 - Hn0);
    % eq. 11
    HM = (H - H0) .* L0 .* L + (HF - HF0) .* (1 - L0.*L);
    % eq. 12
    HV = (1 - c.RHOFW/c.RHOSW) .* ((H - H0) - (HF - HF0)) .* (1 - L0.*L);
    % eq. 10
    HS = HM + HV;
    % last paragraph before Sec. 3.3
    slc = -c.RHOI/c.RHOFW * sum(HS .* A, 'all') / c.AO;
end


% ---- Helper: find time index matching a calendar year ----

function [idx, found] = find_year_idx_safe(ncfile, varname, target_year)
% Return the last index whose calendar year equals target_year.
% found=false and idx=0 if target_year is not present.
% Handles 'days since' and 'years since' time units.
    t    = double(ncread(ncfile, varname));
    info = ncinfo(ncfile, varname);
    units = '';
    for k = 1:length(info.Attributes)
        if strcmp(info.Attributes(k).Name, 'units')
            units = info.Attributes(k).Value;
            break;
        end
    end
    yr = decode_years(t, units);
    hits = find(yr == target_year);
    if isempty(hits)
        idx   = 0;
        found = false;
    else
        idx   = hits(end);
        found = true;
    end
end
