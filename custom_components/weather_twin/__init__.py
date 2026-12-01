import os
import json
import sqlite3
import logging
from datetime import datetime, timedelta
from statistics import median

from homeassistant.core import HomeAssistant
from homeassistant.config_entries import ConfigEntry
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.components import frontend
from homeassistant.util import dt as dt_util

_LOGGER = logging.getLogger(__name__)
DOMAIN = "weather_twin"

DEFAULT_SETTINGS = {
    "temp_sensor": "sensor.outdoor_temperature",
    "gas_sensor": "sensor.gaszahler_kwh",
    "wp_sensor": "",
    "wp_dhw_sensor": "",
    "extra_sensors": [],
    "price_elec": 0.29,
    "price_gas": 0.11,
    "search_days_min": 180,
    "search_days_max": 550,
    "push_ha_sensor": True,
}


def get_settings_path(hass: HomeAssistant) -> str:
    return hass.config.path(".storage", "weather_twin_settings.json")


def load_settings(hass: HomeAssistant) -> dict:
    path = get_settings_path(hass)
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
                return {**DEFAULT_SETTINGS, **data}
        except Exception as e:
            _LOGGER.error("Error loading weather_twin settings: %s", e)
    return dict(DEFAULT_SETTINGS)


def save_settings(hass: HomeAssistant, data: dict):
    path = get_settings_path(hass)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    frontend_dir = hass.config.path("custom_components", DOMAIN, "frontend")
    await hass.http.async_register_static_paths([
        StaticPathConfig("/weather_twin_static", frontend_dir, cache_headers=False)
    ])

    frontend.async_register_built_in_panel(
        hass,
        component_name="iframe",
        sidebar_title="Weather Twin",
        sidebar_icon="mdi:weather-partly-snowy-rainy",
        frontend_url_path="weather-twin",
        config={"url": "/weather_twin_static/index.html"},
        require_admin=False,
    )

    hass.http.register_view(WeatherTwinEntitiesView(hass))
    hass.http.register_view(WeatherTwinSettingsView(hass))
    hass.http.register_view(WeatherTwinCompareView(hass))

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    frontend.async_remove_panel(hass, "weather-twin")
    return True


class WeatherTwinEntitiesView(HomeAssistantView):
    url = "/api/weather_twin/entities"
    name = "api:weather_twin:entities"
    requires_auth = False

    def __init__(self, hass: HomeAssistant):
        self.hass = hass

    async def get(self, request):
        db_path = self.hass.config.path("home-assistant_v2.db")
        def _query():
            uri = f"file:{db_path}?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=10) as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    "SELECT statistic_id, unit_of_measurement FROM statistics_meta ORDER BY statistic_id ASC"
                )
                return [dict(r) for r in cur.fetchall()]
        try:
            entities = await self.hass.async_add_executor_job(_query)
            return self.json({"entities": entities})
        except Exception as e:
            return self.json({"error": str(e)}, status_code=500)


class WeatherTwinSettingsView(HomeAssistantView):
    url = "/api/weather_twin/settings"
    name = "api:weather_twin:settings"
    requires_auth = False

    def __init__(self, hass: HomeAssistant):
        self.hass = hass

    async def get(self, request):
        settings = await self.hass.async_add_executor_job(load_settings, self.hass)
        return self.json(settings)

    async def post(self, request):
        data = await request.json()
        merged = {**DEFAULT_SETTINGS, **data}
        await self.hass.async_add_executor_job(save_settings, self.hass, merged)
        return self.json({"status": "ok", "settings": merged})


class WeatherTwinCompareView(HomeAssistantView):
    url = "/api/weather_twin/compare"
    name = "api:weather_twin:compare"
    requires_auth = False

    def __init__(self, hass: HomeAssistant):
        self.hass = hass

    async def get(self, request):
        days = int(request.query.get("days", 14))
        settings = await self.hass.async_add_executor_job(load_settings, self.hass)
        db_path = self.hass.config.path("home-assistant_v2.db")

        def _run_comparison():
            uri = f"file:{db_path}?mode=ro"
            with sqlite3.connect(uri, uri=True, timeout=10) as conn:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()

                def get_meta_id(entity_id):
                    if not entity_id:
                        return None
                    cur.execute("SELECT id FROM statistics_meta WHERE statistic_id = ?", (entity_id,))
                    r = cur.fetchone()
                    return r["id"] if r else None

                meta_map = {
                    "temp": get_meta_id(settings["temp_sensor"]),
                    "gas": get_meta_id(settings["gas_sensor"]),
                    "wp": get_meta_id(settings["wp_sensor"]),
                    "wp_dhw": get_meta_id(settings.get("wp_dhw_sensor")),
                    "extra": {
                        ent: get_meta_id(ent) for ent in settings.get("extra_sensors", []) if ent
                    },
                }

                if not meta_map["temp"] or not meta_map["gas"] or not meta_map["wp"]:
                    return {"error": "Bitte Temperatur-, Gas- und WP-Sensor im Reiter 'Sensoren & Preise' auswählen und speichern."}

                results = []
                now_local = dt_util.now()
                for i in range(days):
                    dt = now_local - timedelta(days=i)
                    d_str = dt.strftime("%Y-%m-%d")
                    res = self._calc_day(cur, d_str, is_today=(i == 0), settings=settings, meta_map=meta_map, now_local=now_local)
                    if res:
                        results.append(res)
                return {"today": results[0] if results else None, "history": results}

        try:
            data = await self.hass.async_add_executor_job(_run_comparison)
            if "error" in data:
                return self.json(data, status_code=400)

            if data.get("today") and settings.get("push_ha_sensor", True):
                t = data["today"]
                state_val = t["gas_reference_kwh"] if t["matched"] else "No match"
                attrs = {
                    "friendly_name": "WP Comparison Gas Reference",
                    "matched_days_count": t["match_count"],
                    "temp_today_avg": t["temp_today"],
                    "temp_today_night_22_06": t["t_night"],
                    "temp_today_morn_06_14": t["t_morn"],
                    "temp_today_aft_14_22": t["t_aft"],
                    "wp_heating_today": t["wp_kwh"],
                    "wp_dhw_today": t["wp_dhw_kwh"],
                    "extra_ac_electricity_today": t["extra_kwh"],
                    "total_electricity_today_drive_kwh": t["total_elec_kwh"],
                    "gas_reference_median_kwh": t["gas_reference_kwh"],
                    "hist_total_elec_median_kwh": t["hist_total_elec_kwh"],
                    "cost_wp_today": t["cost_wp"],
                    "cost_history_median": t["cost_hist_total"],
                    "savings_today_eur": t["savings_eur"],
                }
                if t["matched"]:
                    attrs["unit_of_measurement"] = "kWh"
                self.hass.states.async_set("sensor.wp_comparison_gas_reference", state_val, attrs)

            return self.json(data)
        except Exception as e:
            _LOGGER.exception("Error in Weather Twin comparison")
            return self.json({"error": str(e)}, status_code=500)

    def _calc_day(self, cur, target_date_str, is_today, settings, meta_map, now_local=None):
        temp_id = meta_map["temp"]
        gas_id = meta_map["gas"]
        wp_id = meta_map["wp"]
        wp_dhw_id = meta_map["wp_dhw"]
        extra_ids = meta_map["extra"]

        table_target = "statistics_short_term" if is_today else "statistics"

        # 1. Temperaturen in 3 Zeitfenstern für den Zieltag ermitteln:
        # Nacht: 22-6 Uhr (Stunden >= 22 oder < 6)
        # Vormittag: 6-14 Uhr (Stunden >= 6 und < 14)
        # Nachmittag: 14-22 Uhr (Stunden >= 14 und < 22)
        cur.execute(
            f"""
            SELECT 
                AVG(mean) AS avg_all,
                AVG(CASE WHEN CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) >= 22 
                           OR CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) < 6 THEN mean END) AS t_night,
                AVG(CASE WHEN CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) >= 6 
                          AND CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) < 14 THEN mean END) AS t_morn,
                AVG(CASE WHEN CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) >= 14 
                          AND CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) < 22 THEN mean END) AS t_aft
            FROM {table_target}
            WHERE metadata_id = ? AND date(start_ts, 'unixepoch', 'localtime') = ?
            """,
            (temp_id, target_date_str),
        )
        t_row = cur.fetchone()
        if not t_row or t_row["avg_all"] is None:
            return None

        t_avg = t_row["avg_all"]
        t_night = t_row["t_night"]
        t_morn = t_row["t_morn"]
        t_aft = t_row["t_aft"]

        # 2. Heutige/Zieltag-Energiewerte holen
        def get_energy_for_day(m_id, tbl, d_str):
            if not m_id:
                return 0.0
            cur.execute(
                f"""
                SELECT COALESCE(MAX(sum) - MIN(sum), 0.0) AS kwh
                FROM {tbl}
                WHERE metadata_id = ? AND date(start_ts, 'unixepoch', 'localtime') = ?
                """,
                (m_id, d_str),
            )
            r = cur.fetchone()
            return round(r["kwh"], 2) if r and r["kwh"] else 0.0

        wp_kwh = get_energy_for_day(wp_id, table_target, target_date_str)
        wp_dhw_kwh = get_energy_for_day(wp_dhw_id, table_target, target_date_str)
        extra_kwh = round(sum([get_energy_for_day(mid, table_target, target_date_str) for mid in extra_ids.values()]), 2)
        total_elec_kwh = round(wp_kwh + wp_dhw_kwh + extra_kwh, 2)

        target_dt = datetime.strptime(target_date_str, "%Y-%m-%d")
        target_date_de = target_dt.strftime("%d.%m.%Y")

        price_elec = float(settings["price_elec"])
        price_gas = float(settings["price_gas"])

        cost_wp = round(wp_kwh * price_elec, 2)
        cost_dhw = round(wp_dhw_kwh * price_elec, 2)
        cost_extra = round(extra_kwh * price_elec, 2)
        cost_total_wp = round(cost_wp + cost_dhw + cost_extra, 2)

        if is_today:
            ref_now = now_local or dt_util.now()
            raw_elapsed = ref_now.hour + (ref_now.minute / 60.0) + (ref_now.second / 3600.0)
            elapsed_hours = max(raw_elapsed, 1.0)
            proj_factor = 24.0 / elapsed_hours
        else:
            raw_elapsed = 24.0
            elapsed_hours = 24.0
            proj_factor = 1.0

        proj_wp_kwh = round(wp_kwh * proj_factor, 2)
        proj_wp_dhw_kwh = round(wp_dhw_kwh * proj_factor, 2)
        proj_extra_kwh = round(extra_kwh * proj_factor, 2)
        proj_total_elec_kwh = round(proj_wp_kwh + proj_wp_dhw_kwh + proj_extra_kwh, 2)

        proj_cost_wp = round(proj_wp_kwh * price_elec, 2)
        proj_cost_dhw = round(proj_wp_dhw_kwh * price_elec, 2)
        proj_cost_extra = round(proj_extra_kwh * price_elec, 2)
        proj_cost_total_wp = round(proj_cost_wp + proj_cost_dhw + proj_cost_extra, 2)

        # 3. Alle historischen Zwillingstage im Suchfenster finden (±1.0 °C in jedem vorhandenen Zeitfenster)
        search_start_ts = (target_dt - timedelta(days=int(settings["search_days_max"]))).timestamp()
        search_end_ts = (target_dt - timedelta(days=int(settings["search_days_min"]))).timestamp()

        where_clauses = []
        params = [temp_id, search_start_ts, search_end_ts]

        if t_night is not None:
            where_clauses.append("h_night IS NOT NULL AND ABS(h_night - ?) <= 1.0")
            params.append(t_night)
        if t_morn is not None:
            where_clauses.append("h_morn IS NOT NULL AND ABS(h_morn - ?) <= 1.0")
            params.append(t_morn)
        if t_aft is not None:
            where_clauses.append("h_aft IS NOT NULL AND ABS(h_aft - ?) <= 1.0")
            params.append(t_aft)

        where_sql = " AND ".join(where_clauses) if where_clauses else "1=1"

        cur.execute(
            f"""
            WITH daily_hist AS (
                SELECT 
                    date(start_ts, 'unixepoch', 'localtime') AS ref_date,
                    AVG(mean) AS h_avg,
                    AVG(CASE WHEN CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) >= 22 
                               OR CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) < 6 THEN mean END) AS h_night,
                    AVG(CASE WHEN CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) >= 6 
                              AND CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) < 14 THEN mean END) AS h_morn,
                    AVG(CASE WHEN CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) >= 14 
                              AND CAST(strftime('%H', start_ts, 'unixepoch', 'localtime') AS INTEGER) < 22 THEN mean END) AS h_aft,
                    COUNT(*) AS cnt
                FROM statistics
                WHERE metadata_id = ? AND start_ts BETWEEN ? AND ?
                GROUP BY ref_date
                HAVING cnt >= 20
            )
            SELECT ref_date, h_avg, h_night, h_morn, h_aft
            FROM daily_hist
            WHERE {where_sql}
            """,
            tuple(params),
        )
        matched_rows = cur.fetchall()

        if not matched_rows:
            return {
                "target_date_iso": target_date_str,
                "target_date": target_date_de,
                "matched": False,
                "match_count": 0,
                "temp_today": round(t_avg, 2),
                "t_night": round(t_night, 1) if t_night is not None else None,
                "t_morn": round(t_morn, 1) if t_morn is not None else None,
                "t_aft": round(t_aft, 1) if t_aft is not None else None,
                "temp_reference": None,
                "ref_t_night": None,
                "ref_t_morn": None,
                "ref_t_aft": None,
                "wp_kwh": wp_kwh,
                "wp_dhw_kwh": wp_dhw_kwh,
                "extra_kwh": extra_kwh,
                "total_elec_kwh": total_elec_kwh,
                "gas_reference_kwh": 0.0,
                "hist_wp_kwh": 0.0,
                "hist_dhw_kwh": 0.0,
                "hist_extra_kwh": 0.0,
                "hist_total_elec_kwh": 0.0,
                "cost_wp": cost_total_wp,
                "cost_wp_detail": {"h": cost_wp, "ww": cost_dhw, "k": cost_extra},
                "cost_gas": 0.0,
                "cost_hist_elec": 0.0,
                "cost_hist_total": 0.0,
                "cost_hist_detail": {"gas": 0.0, "h": 0.0, "ww": 0.0, "k": 0.0},
                "savings_eur": None,
                "is_today": is_today,
                "elapsed_hours": round(elapsed_hours, 2),
                "elapsed_hours_real": round(raw_elapsed, 2),
                "proj_factor": round(proj_factor, 3),
                "proj_wp_kwh": proj_wp_kwh,
                "proj_wp_dhw_kwh": proj_wp_dhw_kwh,
                "proj_extra_kwh": proj_extra_kwh,
                "proj_total_elec_kwh": proj_total_elec_kwh,
                "proj_cost_wp": proj_cost_total_wp,
                "proj_cost_wp_detail": {"h": proj_cost_wp, "ww": proj_cost_dhw, "k": proj_cost_extra},
                "proj_savings_eur": None,
                "matched_days": [],
            }

        # 4. Für alle gefundenen Zwillingstage die Energiewerte abrufen und den Median bilden
        gas_list = []
        hist_wp_list = []
        hist_dhw_list = []
        hist_extra_list = []
        hist_total_cost_list = []
        matched_days = []

        ref_avgs = []
        ref_nights = []
        ref_morns = []
        ref_afts = []

        for m in matched_rows:
            r_date = m["ref_date"]
            if m["h_avg"] is not None:
                ref_avgs.append(m["h_avg"])
            if m["h_night"] is not None:
                ref_nights.append(m["h_night"])
            if m["h_morn"] is not None:
                ref_morns.append(m["h_morn"])
            if m["h_aft"] is not None:
                ref_afts.append(m["h_aft"])

            g_val = get_energy_for_day(gas_id, "statistics", r_date)
            hw_val = get_energy_for_day(wp_id, "statistics", r_date)
            hd_val = get_energy_for_day(wp_dhw_id, "statistics", r_date)
            he_val = round(sum([get_energy_for_day(mid, "statistics", r_date) for mid in extra_ids.values()]), 2)

            gas_list.append(g_val)
            hist_wp_list.append(hw_val)
            hist_dhw_list.append(hd_val)
            hist_extra_list.append(he_val)

            day_elec = round(hw_val + hd_val + he_val, 2)
            day_total_cost = (g_val * price_gas) + (day_elec * price_elec)
            hist_total_cost_list.append(day_total_cost)

            r_dt = datetime.strptime(r_date, "%Y-%m-%d")
            matched_days.append({
                "date": r_dt.strftime("%d.%m.%Y"),
                "date_iso": r_date,
                "temp": round(m["h_avg"], 1) if m["h_avg"] is not None else None,
                "t_night": round(m["h_night"], 1) if m["h_night"] is not None else None,
                "t_morn": round(m["h_morn"], 1) if m["h_morn"] is not None else None,
                "t_aft": round(m["h_aft"], 1) if m["h_aft"] is not None else None,
                "gas_kwh": g_val,
                "elec_kwh": day_elec,
                "cost_total": round(day_total_cost, 2),
            })

        matched_days.sort(key=lambda x: x["date_iso"], reverse=True)

        # Mediane für Verbrauch und Kosten berechnen
        med_gas_kwh = round(median(gas_list), 2)
        med_hist_wp_kwh = round(median(hist_wp_list), 2)
        med_hist_dhw_kwh = round(median(hist_dhw_list), 2)
        med_hist_extra_kwh = round(median(hist_extra_list), 2)
        med_hist_total_elec_kwh = round(med_hist_wp_kwh + med_hist_dhw_kwh + med_hist_extra_kwh, 2)

        cost_gas = round(med_gas_kwh * price_gas, 2)
        cost_hist_wp = round(med_hist_wp_kwh * price_elec, 2)
        cost_hist_dhw = round(med_hist_dhw_kwh * price_elec, 2)
        cost_hist_extra = round(med_hist_extra_kwh * price_elec, 2)
        cost_hist_elec = round(cost_hist_wp + cost_hist_dhw + cost_hist_extra, 2)

        # Median der Gesamtkosten (und Konsistenz mit den Teilkosten)
        cost_hist_total = round(cost_gas + cost_hist_elec, 2)
        savings = round(cost_hist_total - cost_total_wp, 2)
        proj_savings = round(cost_hist_total - proj_cost_total_wp, 2)

        return {
            "target_date_iso": target_date_str,
            "target_date": target_date_de,
            "matched": True,
            "match_count": len(matched_rows),
            "temp_today": round(t_avg, 1),
            "t_night": round(t_night, 1) if t_night is not None else None,
            "t_morn": round(t_morn, 1) if t_morn is not None else None,
            "t_aft": round(t_aft, 1) if t_aft is not None else None,
            "temp_reference": round(median(ref_avgs), 1) if ref_avgs else None,
            "ref_t_night": round(median(ref_nights), 1) if ref_nights else None,
            "ref_t_morn": round(median(ref_morns), 1) if ref_morns else None,
            "ref_t_aft": round(median(ref_afts), 1) if ref_afts else None,
            "wp_kwh": wp_kwh,
            "wp_dhw_kwh": wp_dhw_kwh,
            "extra_kwh": extra_kwh,
            "total_elec_kwh": total_elec_kwh,
            "gas_reference_kwh": med_gas_kwh,
            "hist_wp_kwh": med_hist_wp_kwh,
            "hist_dhw_kwh": med_hist_dhw_kwh,
            "hist_extra_kwh": med_hist_extra_kwh,
            "hist_total_elec_kwh": med_hist_total_elec_kwh,
            "cost_wp": cost_total_wp,
            "cost_wp_detail": {"h": cost_wp, "ww": cost_dhw, "k": cost_extra},
            "cost_gas": cost_gas,
            "cost_hist_elec": cost_hist_elec,
            "cost_hist_total": cost_hist_total,
            "cost_hist_detail": {"gas": cost_gas, "h": cost_hist_wp, "ww": cost_hist_dhw, "k": cost_hist_extra},
            "savings_eur": savings,
            "is_today": is_today,
            "elapsed_hours": round(elapsed_hours, 2),
            "elapsed_hours_real": round(raw_elapsed, 2),
            "proj_factor": round(proj_factor, 3),
            "proj_wp_kwh": proj_wp_kwh,
            "proj_wp_dhw_kwh": proj_wp_dhw_kwh,
            "proj_extra_kwh": proj_extra_kwh,
            "proj_total_elec_kwh": proj_total_elec_kwh,
            "proj_cost_wp": proj_cost_total_wp,
            "proj_cost_wp_detail": {"h": proj_cost_wp, "ww": proj_cost_dhw, "k": proj_cost_extra},
            "proj_savings_eur": proj_savings,
            "matched_days": matched_days,
        }