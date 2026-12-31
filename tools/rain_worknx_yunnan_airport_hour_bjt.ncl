;============================================================
; WORK_yn Yunnan airport hourly precipitation panels, BJT labels.
; Produces 36 hourly panels for a 6x6 overview.
;============================================================

load "$NCARG_ROOT/lib/ncarg/nclscripts/csm/gsn_code.ncl"
load "$NCARG_ROOT/lib/ncarg/nclscripts/csm/gsn_csm.ncl"
load "$NCARG_ROOT/lib/ncarg/nclscripts/csm/contributed.ncl"
load "$NCARG_ROOT/lib/ncarg/nclscripts/wrf/WRFUserARW.ncl"

function bjt_label(tstr:string, style:integer)
local yy, mm, dd, hh, mins, secs, units, utc_value, bjt_value, calendar
begin
  yy   = toint(str_get_cols(tstr, 0, 3))
  mm   = toint(str_get_cols(tstr, 5, 6))
  dd   = toint(str_get_cols(tstr, 8, 9))
  hh   = toint(str_get_cols(tstr, 11, 12))
  mins = toint(str_get_cols(tstr, 14, 15))
  secs = toint(str_get_cols(tstr, 17, 18))

  units = "hours since 1900-01-01 00:00:00"
  utc_value = cd_inv_calendar(yy, mm, dd, hh, mins, secs, units, 0)
  bjt_value = utc_value + 8.0
  bjt_value@units = units
  calendar = cd_calendar(bjt_value, 0)

  if (style.eq.1) then
    return sprinti("%0.4i", toint(calendar(0,0))) + sprinti("%0.2i", toint(calendar(0,1))) + sprinti("%0.2i", toint(calendar(0,2))) + sprinti("%0.2i", toint(calendar(0,3)))
  end if
  if (style.eq.2) then
    return sprinti("%0.2i", toint(calendar(0,1))) + "-" + sprinti("%0.2i", toint(calendar(0,2))) + " " + sprinti("%0.2i", toint(calendar(0,3))) + ":00"
  end if
  if (style.eq.3) then
    return sprinti("%0.4i", toint(calendar(0,0))) + sprinti("%0.2i", toint(calendar(0,1))) + sprinti("%0.2i", toint(calendar(0,2))) + "_" + sprinti("%0.2i", toint(calendar(0,3)))
  end if
  return sprinti("%0.2i", toint(calendar(0,3))) + ":00"
end

begin
  wrf_dir = getenv("WORK_YN_WRF_DIR")
  out_dir = getenv("WORK_YN_YUNNAN_AIRPORT_PNG_DIR")
  regional_domain = getenv("WORK_YN_REGIONAL_DOMAIN")
  province_shp_file = getenv("YUNNAN_PROVINCE_SHP_FILE")
  city_shp_file = getenv("YUNNAN_CITY_SHP_FILE")
  accum_hours_text = getenv("RAIN_ACCUM_HOURS")
  legacy_county_shp_file = getenv("YUNNAN_COUNTY_SHP_FILE")
  component_mode = getenv("RAIN_COMPONENT_MODE")
  output_area = getenv("RAIN_OUTPUT_AREA")

  if (wrf_dir.eq."") then
    wrf_dir = getenv("WORK_NX_WRF_DIR")
  end if
  if (out_dir.eq."") then
    out_dir = getenv("WORK_NX_YUNNAN_AIRPORT_PNG_DIR")
  end if
  if (wrf_dir.eq."") then
    wrf_dir = "."
  end if
  if (out_dir.eq."") then
    out_dir = "worknx_yunnan_airport_hourly_png"
  end if
  if (ismissing(regional_domain) .or. regional_domain.eq."") then
    regional_domain = "d01"
  end if
  if (regional_domain.ne."d01" .and. regional_domain.ne."d02") then
    print("ERROR: WORK_YN_REGIONAL_DOMAIN must be d01 or d02, got " + regional_domain)
    exit
  end if
  if (ismissing(province_shp_file)) then
    province_shp_file = ""
  end if
  if (ismissing(city_shp_file)) then
    city_shp_file = ""
  end if
  if (ismissing(accum_hours_text) .or. accum_hours_text.eq."") then
    accum_hours = 1
  else
    accum_hours = toint(accum_hours_text)
  end if
  if (accum_hours.lt.1) then
    accum_hours = 1
  end if
  if (ismissing(legacy_county_shp_file)) then
    legacy_county_shp_file = ""
  end if
  if (city_shp_file.eq."" .and. legacy_county_shp_file.ne."") then
    city_shp_file = legacy_county_shp_file
  end if
  if (ismissing(component_mode) .or. component_mode.eq."") then
    component_mode = "total"
  end if
  if (ismissing(output_area) .or. output_area.eq."") then
    output_area = "yunnan_airport"
  end if

  system("mkdir -p " + out_dir)
  selected_wrf = getenv("IAPLACS_WRF_SOURCE")
  if (ismissing(selected_wrf)) then
    files = systemfunc("ls -1 " + wrf_dir + "/wrfout_" + regional_domain + "_*")
  else
    files = new(1,string)
    files(0) = selected_wrf
  end if
  if (dimsizes(files).eq.0) then
    print("ERROR: no wrfout_" + regional_domain + " files in " + wrf_dir)
    exit
  end if

  airport_lons = (/98.533300, 100.762222, 99.783889, 100.022500/)
  airport_lats = (/24.400000, 21.973611, 22.417778, 23.738333/)
  plane_scale_outer = 0.245
  plane_scale_inner = 0.195

  if (component_mode.eq."frozen") then
    rain_levs = (/0.1, 0.5, 1.0, 2.5, 5.0, 10.0, 15.0, 20.0/)
    ; Preserve the palette; values above 20 mm retain the highest color.
    fill_colors = (/2,3,4,5,6,7,8,9,9/)
  else if (accum_hours.eq.1) then
    ; CMA hourly precipitation classes: no rain, 0-2.5, 2.5-5, 5-10,
    ; 10-25, 25-50, 50-100 and above 100 mm.
    rain_levs = (/0.0, 2.5, 5.0, 10.0, 25.0, 50.0, 100.0/)
    fill_colors = (/2,3,4,5,6,7,8,9/)
  else
    rain_levs = (/0, 1.5, 7.0, 15.0, 40.0, 50.0/)
    fill_colors = (/2,3,4,5,6,7/)
  end if
  end if
  wks_type = "png"
  wks_type@wkWidth = 1800
  wks_type@wkHeight = 1800

  do ifile = 0, dimsizes(files)-1
    f = addfile(files(ifile), "r")
    times = wrf_user_getvar(f, "times", -1)
    ntimes = dimsizes(times)
    start_idx = 13
    end_idx = min((/48, ntimes - 1/))

    if (end_idx.lt.start_idx) then
      print("WARNING: fewer than T13 fields in " + files(ifile))
      delete(f)
      continue
    end if

    lat2d = f->XLAT(0,:,:)
    lon2d = f->XLONG(0,:,:)
    ; d02 is the operational regional domain. Follow its actual geographic
    ; coverage with a narrow border so future nested-domain updates do not
    ; retain the obsolete Yunnan-only window or create excess blank space.
    if (regional_domain.eq."d02") then
      lon_min = min(lon2d) - 0.10
      lon_max = max(lon2d) + 0.10
      lat_min = min(lat2d) - 0.10
      lat_max = max(lat2d) + 0.10
    else
      lon_min = 97.0
      lon_max = 106.7
      lat_min = 21.0
      lat_max = 29.7
    end if
    if (component_mode.eq."frozen") then
      ; Accumulated snow/ice, graupel and hail, in mm water equivalent.
      if (isfilevar(f, "SNOWNC")) then
        rain_all = f->SNOWNC
      else if (isfilevar(f, "GRAUPELNC")) then
        rain_all = f->GRAUPELNC * 0.0
      else if (isfilevar(f, "HAILNC")) then
        rain_all = f->HAILNC * 0.0
      else
        print("ERROR: frozen mode requires SNOWNC, GRAUPELNC or HAILNC in " + files(ifile))
        delete(f)
        exit
      end if
      end if
      end if
      if (isfilevar(f, "GRAUPELNC")) then
        rain_all = rain_all + f->GRAUPELNC
      end if
      if (isfilevar(f, "HAILNC")) then
        rain_all = rain_all + f->HAILNC
      end if
    else
      ; Preserve the operational total-precipitation product.
      rain_all = f->RAINNC + f->RAINC
      if (isfilevar(f, "GRAUPELNC")) then
        rain_all = rain_all + f->GRAUPELNC
      end if
      if (isfilevar(f, "HAILNC")) then
        rain_all = rain_all + f->HAILNC
      end if
    end if
    init_bjt = bjt_label(f@START_DATE, 3)

    if (accum_hours.eq.1) then
      first_end_idx = start_idx
    else
      first_end_idx = start_idx + accum_hours - 1
    end if
    do it = first_end_idx, end_idx, accum_hours
      accum_start_idx = it - accum_hours
      if (accum_hours.eq.1) then
        accum_start_idx = it - 1
      end if
      file_start = bjt_label(times(accum_start_idx), 1)
      file_end = bjt_label(times(it), 1)
      rain_h = rain_all(it,:,:) - rain_all(accum_start_idx,:,:)
      ; Keep dry cells as finite under-range values so sparse precipitation
      ; cannot be interpolated across the full regional map by NCL.
      rain_h = where(rain_h.lt.0.01, -1.0, rain_h)
      rain_h@lat2d = lat2d
      rain_h@lon2d = lon2d

      if (accum_hours.eq.1) then
        out_name = init_bjt + "_" + output_area + "_rain_hour_" + file_start + "-" + file_end + "_BJT"
      else
        out_name = init_bjt + "_combined_accum_" + sprinti("%0.2i",accum_hours) + "h_" + file_start + "-" + file_end + "_BJT_grid"
      end if
      wks = gsn_open_wks(wks_type, out_dir + "/" + out_name)
      if (accum_hours.eq.1) then
        cmap = (/(/1.00,1.00,1.00/), (/0.00,0.00,0.00/), (/1.00,1.00,1.00/), \
                 (/0.86,0.97,0.82/), (/0.60,0.91,0.52/), (/0.31,0.76,0.29/), \
                 (/0.12,0.62,0.18/), (/0.33,0.65,0.87/), (/0.00,0.00,0.86/), \
                 (/0.86,0.00,0.78/)/)
      else
        cmap = (/(/1.00,1.00,1.00/), (/0.00,0.00,0.00/), (/1.00,1.00,1.00/), \
                 (/0.42,0.86,0.40/), (/0.25,0.72,0.25/), (/0.42,0.68,0.90/), \
                 (/0.10,0.05,1.00/), (/0.92,0.00,0.92/), (/116.0/255,30.0/255,7.0/255/)/)
      end if
      gsn_define_colormap(wks, cmap)

      res = True
      res@gsnDraw = False
      res@gsnFrame = False
      res@gsnMaximize = True
      res@gsnAddCyclic = False
      res@cnFillOn = True
      res@cnLinesOn = False
      res@cnLineLabelsOn = False
      res@cnInfoLabelOn = False
      res@cnLevelSelectionMode = "ExplicitLevels"
      res@cnLevels = rain_levs
      res@cnFillColors = fill_colors
      res@cnMissingValFillColor = "white"
      res@cnFillDrawOrder = "PreDraw"
      res@mpOutlineBoundarySets = "NoBoundaries"
      res@mpFillOn = False
      res@mpProjection = "CylindricalEquidistant"
      res@mpMinLonF = lon_min
      res@mpMaxLonF = lon_max
      res@mpMinLatF = lat_min
      res@mpMaxLatF = lat_max
      res@sfXArray = lon2d
      res@sfYArray = lat2d
      res@pmTickMarkDisplayMode = "Always"
      res@gsnMajorLonSpacing = 2.0
      res@gsnMajorLatSpacing = 2.0
      res@tmXMajorGrid = False
      res@tmYMajorGrid = False
      res@tmXMinorGrid = False
      res@tmYMinorGrid = False
      res@tmXBLabelFont = "Times-Bold"
      res@tmXBLabelFontColor = "black"
      res@tmXBLabelFontHeightF = 0.025
      res@tmXBLabelFontThicknessF = 6
      res@tmYLLabelFont = "Times-Bold"
      res@tmYLLabelFontColor = "black"
      res@tmYLLabelFontHeightF = 0.025
      res@tmYLLabelFontThicknessF = 6
      res@tmBorderLineColor = "black"
      res@tmBorderThicknessF = 5
      if (accum_hours.gt.1) then
        res@tiMainString = sprinti("%0.2i",accum_hours) + " h accumulation " + bjt_label(times(accum_start_idx),2) + "-" + bjt_label(times(it),4)
        res@tiMainFont = "Times-Bold"
        res@tiMainFontThicknessF = 3.0
        res@tiMainFontHeightF = 0.04
        res@tiMainFontColor = "black"
      end if
      res@lbLabelFont = "Times-Bold"
      res@lbLabelFontThicknessF = 5.0
      res@lbLabelFontColor = "black"
      if (component_mode.eq."frozen") then
        res@cnExplicitLabelBarLabelsOn = True
        res@lbLabelAlignment = "InteriorEdges"
        res@lbAutoManage = False
        res@lbLabelAutoStride = False
        res@lbLabelStride = 1
        res@lbLabelStrings = (/"0.1", "0.5", "1", "2.5", "5", "10", "15", "20"/)
      end if
      res@lbLabelBarOn = True
      res@lbOrientation = "Vertical"
      res@pmLabelBarDisplayMode = "Always"
      res@pmLabelBarSide = "Right"

      plot = gsn_csm_contour_map(wks, rain_h, res)

      if (city_shp_file.ne."" .and. fileexists(city_shp_file)) then
        city_shp_res = True
        city_shp_res@gsLineColor = "black"
        city_shp_res@gsLineThicknessF = 2.8
        city_shp_line = gsn_add_shapefile_polylines(wks, plot, city_shp_file, city_shp_res)
      end if

      if (province_shp_file.ne."" .and. fileexists(province_shp_file)) then
        province_shp_res = True
        province_shp_res@gsLineColor = "black"
        province_shp_res@gsLineThicknessF = 4.5
        province_shp_line = gsn_add_shapefile_polylines(wks, plot, province_shp_file, province_shp_res)
      end if

      plane_back = new(dimsizes(airport_lons), graphic)
      plane_face = new(dimsizes(airport_lons), graphic)
      plane_x_template = (/1.8, -1.1, -0.35, -1.35, 0.1, -1.1, 1.8/)
      plane_y_template = (/0.0, 0.34, 0.08, 0.86, 0.0, -0.34, 0.0/)

      plane_back_res = True
      plane_back_res@gsFillColor = "white"
      plane_back_res@gsEdgesOn = False
      plane_face_res = True
      plane_face_res@gsFillColor = "black"
      plane_face_res@gsEdgesOn = False

      do ia = 0, dimsizes(airport_lons)-1
        plane_x_outer = airport_lons(ia) + plane_scale_outer * plane_x_template
        plane_y_outer = airport_lats(ia) + plane_scale_outer * plane_y_template
        plane_x_inner = airport_lons(ia) + plane_scale_inner * plane_x_template
        plane_y_inner = airport_lats(ia) + plane_scale_inner * plane_y_template
        plane_back(ia) = gsn_add_polygon(wks, plot, plane_x_outer, plane_y_outer, plane_back_res)
        plane_face(ia) = gsn_add_polygon(wks, plot, plane_x_inner, plane_y_inner, plane_face_res)
      end do

      draw(plot)
      frame(wks)
      delete([/plot, wks, rain_h/])
    end do
    delete([/f, times, rain_all/])
  end do
end
