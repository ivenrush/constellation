# -*- coding: utf-8 -*-
"""
qimen_auto_signals.py
=====================
Отдельный облачный Крон-скрипт автоматических сигналов Даосского Ци Мэнь (王凤麟道家奇门):
- Правило 5-минутного смещения (:x5 для 10-минуток, :55 для 2-часовок, 22:55 для дня).
- Тихие ночные часы (по умолчанию 21:00 – 05:30 локального времени, МСК UTC+3).
- Утренняя сводка в 05:30 (1 раз в сутки):
  * Столп дня (с выделением, если наступил День Гэн 庚 или День Дзя 甲)
  * Дневная декада (любая из 6, с выделением если Декада Гэн 甲申 庚)
  * Анонс или текущий статус Часовой Декады Гэн (напр. «сегодня в 14:55 (~15:00) наступит 甲申 庚»)
  * Расписание дневных часов 庚/甲 и Минутных Декад Гэн на день (05:30–21:00)
- Сигналы по факту наступления в течение дня (05:30–21:00):
  * Каждая 10-минутка со столпом Гэн (庚) или Дзя (甲) + указание всех 3 декад (Дневная, Часовая, Минутная)
  * Каждая 2-часовка со столпом Гэн (庚) или Дзя (甲) + указание всех 3 декад
  * Отдельный яркий алерт при наступлении Минутной Декады Гэн (甲申 庚) и Часовой Декады Гэн (甲申 庚)
- Конфигурация (тумблеры, тихие часы, часовой пояс, чат) и журнал синхронизируются с Firebase RTDB
  и управляются прямо из оффлайн-калькулятора index3.html.
"""

import os
import sys
import json
import argparse
import requests
from datetime import datetime, date, timezone, timedelta

DEFAULT_RTDB_BASE = 'https://constellation-e9fcd-default-rtdb.europe-west1.firebasedatabase.app'

STEMS = ['甲', '乙', '丙', '丁', '戊', '己', '庚', '辛', '壬', '癸']
BRANCHES = ['子', '丑', '寅', '卯', '辰', '巳', '午', '未', '申', '酉', '戌', '亥']
JIA_ZI_60 = [STEMS[i % 10] + BRANCHES[i % 12] for i in range(60)]

# (Leader Branch Offset -> Xun Name, Hidden Leader Stem, Empty Branches, Russian Label)
XUN_DICT = {
    0:  ('甲子', '戊', '戌亥', 'Ву'),
    10: ('甲戌', '己', '申酉', 'Цзи'),
    8:  ('甲申', '庚', '午未', 'Гэн'),
    6:  ('甲午', '辛', '辰巳', 'Синь'),
    4:  ('甲辰', '壬', '寅卯', 'Жэнь'),
    2:  ('甲寅', '癸', '子丑', 'Гуй'),
}

STEM_RU = {
    '甲': 'Дзя', '乙': 'И', '丙': 'Бин', '丁': 'Дин', '戊': 'Ву',
    '己': 'Цзи', '庚': 'Гэн', '辛': 'Синь', '壬': 'Жэнь', '癸': 'Гуй',
}

DOW_RU = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс']

DEFAULT_CONFIG = {
    'enabled': True,
    'tzOffset': -180,        # как getTimezoneOffset() в JS: -180 = UTC+3 (МСК)
    'quietStart': '21:00',   # начало тишины (включительно)
    'quietEnd': '05:30',     # окончание тишины (в 05:30 работа возобновляется)
    'rules': {
        'morningDigest': True,
        'geng10m': True,
        'gengHour': True,
        'jia10m': True,
        'jiaHour': True,
        'gengMinDecade': True,
        'gengHourDecade': True,
    }
}


def load_dotenv():
    env_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), '.env')
    if os.path.exists(env_file):
        with open(env_file, 'r', encoding='utf-8') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    k, v = line.split('=', 1)
                    k = k.strip()
                    v = v.strip().strip("'").strip('"')
                    if k and v and k not in os.environ:
                        os.environ[k] = v


load_dotenv()


def get_decade_info(gz_str):
    """Точный расчет декады 60 Цзя Цзы (pos_in_xun от 1 до 10, где 甲=1, 庚=7, 癸=10)."""
    if not gz_str or len(gz_str) < 2:
        return None
    s, b = gz_str[0], gz_str[1]
    if s not in STEMS or b not in BRANCHES:
        return None
    s_idx = STEMS.index(s)
    b_idx = BRANCHES.index(b)
    l_b_idx = (b_idx - s_idx) % 12
    xun_name, leader_stem, empty_b, ru_name = XUN_DICT[l_b_idx]
    lead_idx = JIA_ZI_60.index(xun_name)
    members = [JIA_ZI_60[(lead_idx + k) % 60] for k in range(10)]
    return {
        'gz': gz_str,
        'stem': s,
        'branch': b,
        'xun_name': xun_name,
        'leader_stem': leader_stem,
        'ru_name': ru_name,
        'empty': empty_b,
        'pos_in_xun': s_idx + 1,
        'is_geng_decade': (leader_stem == '庚'),
        'members': members,
    }


def format_decade_label(dec_info, include_pos=True, highlight_geng=False, role_label=None):
    """Форматирует название декады; ярко выделяет Декаду Гэн (甲申 庚)."""
    if not dec_info:
        return '—'
    base = f"{dec_info['xun_name']}({dec_info['leader_stem']})"
    pos_txt = f" • {dec_info['pos_in_xun']}/10" if include_pos else ""
    if dec_info['is_geng_decade'] and highlight_geng:
        prefix = f"{role_label} " if role_label else ""
        return f"🔥 <b>{prefix}ДЕКАДА ГЭН {base}</b>{pos_txt}"
    return f"<b>{base}</b>{pos_txt}"


def calc_pillars_and_blocks(local_dt):
    """
    Чистый расчет Дня, Часа (2ч) и 10-минутки (刻盘) по правилу 5-минутного смещения Даосского Ци Мэнь.
    100% идентичен calc5Pillars() в оффлайн-калькуляторе index3.html и yinpan_engine_offline.py.
    Принимает naive datetime в локальном времени пользователя.
    """
    naive = local_dt.replace(tzinfo=None)
    eff = naive + timedelta(minutes=5)

    # День смещается в 23:00 эффективного времени (22:55 реального)
    calc_day_dt = eff + timedelta(days=1) if eff.hour == 23 else eff
    day_offset = (date(calc_day_dt.year, calc_day_dt.month, calc_day_dt.day) - date(1900, 1, 31)).days
    day_gz_idx = (day_offset + 40) % 60
    gz_day = JIA_ZI_60[day_gz_idx]

    # Часовой 2-часовой столп (границы :55 нечетных часов -> четные 01, 03, ... в eff)
    h_branch_idx = ((eff.hour + 1) // 2) % 12
    h_branch = BRANCHES[h_branch_idx]
    d_stem_idx = STEMS.index(gz_day[0])
    h_start_stem_idx = (d_stem_idx % 5) * 2
    h_stem = STEMS[(h_start_stem_idx + h_branch_idx) % 10]
    gz_hour = h_stem + h_branch

    # 10-минутный столп (границы :x5 -> :x0 в eff)
    min_in_2h = (0 if eff.hour % 2 == 1 else 60) + eff.minute
    ke_branch_idx = (min_in_2h // 10) % 12
    ke_branch = BRANCHES[ke_branch_idx]
    h_stem_idx = STEMS.index(h_stem)
    ke_start_stem_idx = (h_stem_idx % 5) * 2
    ke_stem = STEMS[(ke_start_stem_idx + ke_branch_idx) % 10]
    gz_minute = ke_stem + ke_branch

    # Точные локальные границы текущего 10-мин блока (:x5)
    block_eff_min = (eff.minute // 10) * 10
    min_eff_start = eff.replace(minute=block_eff_min, second=0, microsecond=0)
    min_start = min_eff_start - timedelta(minutes=5)
    min_end = min_start + timedelta(minutes=10)

    # Точные локальные границы текущего 2-часового блока (:55)
    if eff.hour % 2 == 1:
        hour_eff_start = eff.replace(minute=0, second=0, microsecond=0)
    else:
        hour_eff_start = (eff - timedelta(hours=1)).replace(minute=0, second=0, microsecond=0)
    hour_start = hour_eff_start - timedelta(minutes=5)
    hour_end = hour_start + timedelta(hours=2)

    day_dec = get_decade_info(gz_day)
    hour_dec = get_decade_info(gz_hour)
    min_dec = get_decade_info(gz_minute)

    min_decade_start = min_start - timedelta(minutes=(min_dec['pos_in_xun'] - 1) * 10)
    min_decade_end = min_decade_start + timedelta(minutes=100)

    hour_decade_start = hour_start - timedelta(hours=(hour_dec['pos_in_xun'] - 1) * 2)
    hour_decade_end = hour_decade_start + timedelta(hours=20)

    return {
        'local_dt': naive,
        'gz_day': gz_day,
        'gz_hour': gz_hour,
        'gz_minute': gz_minute,
        'day_dec': day_dec,
        'hour_dec': hour_dec,
        'min_dec': min_dec,
        'min_start': min_start,
        'min_end': min_end,
        'hour_start': hour_start,
        'hour_end': hour_end,
        'min_decade_start': min_decade_start,
        'min_decade_end': min_decade_end,
        'hour_decade_start': hour_decade_start,
        'hour_decade_end': hour_decade_end,
    }


def parse_hhmm(hhmm_str, default_h, default_m):
    try:
        parts = str(hhmm_str).strip().split(':')
        return int(parts[0]) % 24, int(parts[1]) % 60
    except Exception:
        return default_h, default_m


def is_in_quiet_hours(dt_naive, quiet_start='21:00', quiet_end='05:30'):
    """Возвращает True, если время попадает в тихие часы (например, 21:00..05:29)."""
    qs_h, qs_m = parse_hhmm(quiet_start, 21, 0)
    qe_h, qe_m = parse_hhmm(quiet_end, 5, 30)
    cur_m = dt_naive.hour * 60 + dt_naive.minute
    qs_total = qs_h * 60 + qs_m
    qe_total = qe_h * 60 + qe_m
    if qs_total == qe_total:
        return False
    if qs_total > qe_total:
        return cur_m >= qs_total or cur_m < qe_total
    return qs_total <= cur_m < qe_total


def get_tz_from_offset(tz_offset_min):
    try:
        return timezone(timedelta(minutes=-int(tz_offset_min)))
    except Exception:
        return timezone(timedelta(hours=3))


def tz_short_label(tz_offset_min):
    try:
        hours = -int(tz_offset_min) / 60.0
        if abs(hours - 3.0) < 0.01:
            return 'МСК'
        sign = '+' if hours >= 0 else ''
        if hours.is_integer():
            return f'UTC{sign}{int(hours)}'
        return f'UTC{sign}{hours:.1f}'
    except Exception:
        return 'МСК'


def merge_config(remote_cfg):
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if isinstance(remote_cfg, dict):
        for k in ('enabled', 'tzOffset', 'quietStart', 'quietEnd', 'chatId', 'botToken'):
            if k in remote_cfg and remote_cfg[k] is not None and remote_cfg[k] != '':
                cfg[k] = remote_cfg[k]
        if isinstance(remote_cfg.get('rules'), dict):
            for rk, rv in remote_cfg['rules'].items():
                if rk in cfg['rules']:
                    cfg['rules'][rk] = bool(rv)
    return cfg


def send_telegram_message(bot_token, chat_id, text):
    if not bot_token or not chat_id:
        print(f"Telegram send skipped: token={'SET' if bot_token else 'EMPTY'}, chat_id={chat_id}")
        return False
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    payload = {
        'chat_id': str(chat_id),
        'text': text,
        'parse_mode': 'HTML',
        'disable_web_page_preview': True,
    }
    try:
        r = requests.post(url, json=payload, timeout=15)
        res = r.json()
        if res.get('ok'):
            print(f"[AutoSignals] Telegram alert sent to {chat_id}")
            return True
        print(f"[AutoSignals] Telegram error: {res}")
        return False
    except Exception as e:
        print(f"[AutoSignals] Telegram request failed: {e}")
        return False


def format_decades_block(info):
    """Общий блок 3 декад для сообщений 10-минутки и часа."""
    d_lbl = format_decade_label(info['day_dec'], include_pos=True, highlight_geng=True)
    h_lbl = format_decade_label(
        info['hour_dec'],
        include_pos=True,
        highlight_geng=True,
        role_label='ЧАСОВАЯ'
    )
    m_lbl = format_decade_label(
        info['min_dec'],
        include_pos=True,
        highlight_geng=True,
        role_label='МИНУТНАЯ'
    )
    lines = [
        "📚 <b>Декады (входит в):</b>",
        f"• 📅 Дневная: {d_lbl}",
        f"• ⏰ Часовая: {h_lbl}",
        f"• ⏱️ Минутная: {m_lbl} (пуст. {info['min_dec']['empty']})",
    ]
    return "\n".join(lines)


def build_morning_digest_message(now_local, tz_label, quiet_start='21:00', quiet_end='05:30'):
    """Формирует утреннюю сводку в 05:30: день, дневная декада, прогноз Декады Гэн и расписание 庚/甲 на день."""
    info = calc_pillars_and_blocks(now_local)
    d_gz = info['gz_day']
    d_dec = info['day_dec']
    dow = DOW_RU[now_local.weekday()]

    lines = [f"🌅 <b>[УТРЕННИЙ ОБЗОР] {now_local.strftime('%d.%m.%Y')} ({dow})</b>\n"]

    # Столп дня
    day_tag = ""
    if d_gz[0] == '庚':
        day_tag = "  ⚔️🔥 <b>НАСТУПИЛ ДЕНЬ ГЭН!</b>"
    elif d_gz[0] == '甲':
        day_tag = "  👑🔥 <b>НАСТУПИЛ ДЕНЬ ДЗЯ!</b>"
    lines.append(f"📅 Столп дня: <b>{d_gz}</b>{day_tag}")

    # Дневная декада (всегда раз в сутки в 05:30, любая декада)
    if d_dec['is_geng_decade']:
        lines.append(
            f"📌 Дневная декада: 🔥 <b>АКТИВНА ДЕКАДА ГЭН {d_dec['xun_name']}({d_dec['leader_stem']})</b> "
            f"• День {d_dec['pos_in_xun']}/10 (пуст. {d_dec['empty']})"
        )
    else:
        lines.append(
            f"📌 Дневная декада: <b>{d_dec['xun_name']}({d_dec['leader_stem']})</b> "
            f"• День {d_dec['pos_in_xun']}/10 (пуст. {d_dec['empty']})"
        )

    # Текущий час на момент 05:30 (обычно 04:55–06:55)
    cur_h = info['gz_hour']
    h_dec = info['hour_dec']
    cur_h_notes = []
    if cur_h[0] == '庚':
        cur_h_notes.append("⚔️ Час ГЭН")
    elif cur_h[0] == '甲':
        cur_h_notes.append("👑 Час ДЗЯ")
    if h_dec['is_geng_decade']:
        cur_h_notes.append(f"🔥 ЧАСОВАЯ ДЕКАДА ГЭН ({h_dec['pos_in_xun']}/10, до {info['hour_decade_end'].strftime('%d.%m %H:%M')})")
    h_note_str = f" — {', '.join(cur_h_notes)}" if cur_h_notes else f" (дек. {h_dec['xun_name']}({h_dec['leader_stem']}))"
    lines.append(f"⏰ Сейчас час ({info['hour_start'].strftime('%H:%M')}–{info['hour_end'].strftime('%H:%M')}): <b>{cur_h}</b>{h_note_str}")

    # Сканируем 2-часовки дня с 05:30 до quiet_start (21:00) независимо от того, во сколько вызван обзор
    qs_h, qs_m = parse_hhmm(quiet_start, 21, 0)
    qe_h, qe_m = parse_hhmm(quiet_end, 5, 30)
    morning_start = now_local.replace(hour=qe_h, minute=qe_m, second=0, microsecond=0)
    day_end_scan = now_local.replace(hour=qs_h, minute=qs_m, second=0, microsecond=0)
    if day_end_scan <= morning_start:
        day_end_scan = now_local.replace(hour=21, minute=0, second=0, microsecond=0)

    # Начинаем с первого нечетного блока дня (04:55 -> след. 06:55..20:55)
    morning_anchor = calc_pillars_and_blocks(morning_start)
    t_h = morning_anchor['hour_start'] + timedelta(hours=2)
    day_hours_lines = []
    hour_geng_decade_start_str = None
    while t_h < day_end_scan:
        if not is_in_quiet_hours(t_h, quiet_start, quiet_end):
            p_h = calc_pillars_and_blocks(t_h + timedelta(minutes=1))
            ghz = p_h['gz_hour']
            hdec = p_h['hour_dec']
            end_str = (t_h + timedelta(hours=2)).strftime('%H:%M')
            if ghz == '甲申':
                hour_geng_decade_start_str = (
                    f"{t_h.strftime('%H:%M')} (~15:00 {tz_label}, длится до {p_h['hour_decade_end'].strftime('%d.%m %H:%M')})"
                )
            if ghz[0] in ('庚', '甲'):
                icon = "⚔️" if ghz[0] == '庚' else "👑"
                extra = " 🔥 <b>старт Часовой Декады Гэн!</b>" if ghz == '甲申' else f" (дек. {hdec['xun_name']}({hdec['leader_stem']}))"
                day_hours_lines.append(f"• {t_h.strftime('%H:%M')}–{end_str} {icon} <b>{ghz}</b>{extra}")
        t_h += timedelta(hours=2)

    if hour_geng_decade_start_str:
        lines.append(f"\n🚨 <b>Часовая декада Гэн сегодня:</b>\n🔥 В <b>{hour_geng_decade_start_str}</b> наступит <b>甲申 (庚)</b>!")

    if day_hours_lines:
        lines.append("\n📋 <b>Часы Гэн/Дзя сегодня днём:</b>")
        lines.extend(day_hours_lines)

    # Сканируем Минутные Декады Гэн (甲申) на весь дневной интервал (05:30–21:00)
    t_m = morning_anchor['min_start']
    if morning_anchor['min_dec']['is_geng_decade'] and morning_anchor['min_decade_end'] > morning_start + timedelta(minutes=15):
        min_dec_windows = [f"{morning_anchor['min_decade_start'].strftime('%H:%M')}–{morning_anchor['min_decade_end'].strftime('%H:%M')}"]
        t_m = morning_anchor['min_decade_end']
    else:
        min_dec_windows = []
    while t_m < day_end_scan:
        p_m = calc_pillars_and_blocks(t_m + timedelta(minutes=1))
        if p_m['gz_minute'] == '甲申' and not is_in_quiet_hours(t_m, quiet_start, quiet_end):
            min_dec_windows.append(f"{t_m.strftime('%H:%M')}–{(t_m + timedelta(minutes=100)).strftime('%H:%M')}")
            t_m += timedelta(minutes=100)
        else:
            t_m += timedelta(minutes=10)

    if min_dec_windows:
        lines.append(f"\n⚡ <b>Минутные декады Гэн (甲申 庚) сегодня:</b>\n• " + "  • ".join(min_dec_windows))

    return "\n".join(lines)


def build_10m_message(info, tz_label, is_test=False):
    gz_min = info['gz_minute']
    if is_test and gz_min[0] not in ('庚', '甲'):
        header = f"🧪 <b>[ТЕСТ 10-МИНУТКИ] {gz_min}</b>"
    else:
        is_geng = (gz_min[0] == '庚')
        icon = "⚔️" if is_geng else "👑"
        stem_label = "ГЭН" if is_geng else "ДЗЯ"
        extra = " 🔥 <i>(старт Минутной Декады Гэн)</i>" if gz_min == '甲申' else ""
        header = f"{icon} <b>[10-МИНУТКА {stem_label}] {gz_min}</b>{extra}"

    lines = [
        header,
        f"⏰ <b>{info['min_start'].strftime('%H:%M')} – {info['min_end'].strftime('%H:%M')} {tz_label}</b> "
        f"(Час: <b>{info['gz_hour']}</b> | День: <b>{info['gz_day']}</b>)\n",
        format_decades_block(info),
    ]
    return "\n".join(lines)


def build_hour_message(info, tz_label):
    gz_h = info['gz_hour']
    is_geng = (gz_h[0] == '庚')
    icon = "⚔️" if is_geng else "👑"
    stem_label = "ГЭН" if is_geng else "ДЗЯ"
    extra = " 🔥 <i>(старт Часовой Декады Гэн)</i>" if gz_h == '甲申' else ""

    lines = [
        f"{icon} <b>[ЧАС {stem_label} (2ч)] {gz_h}</b>{extra}",
        f"⏰ <b>{info['hour_start'].strftime('%H:%M')} – {info['hour_end'].strftime('%H:%M')} {tz_label}</b> "
        f"(10-мин: <b>{info['gz_minute']}</b> | День: <b>{info['gz_day']}</b>)\n",
        format_decades_block(info),
    ]
    return "\n".join(lines)


def build_geng_minute_decade_message(info, tz_label):
    d_dec = info['day_dec']
    h_dec = info['hour_dec']
    m_dec = info['min_dec']
    rem_min = max(int((info['min_decade_end'] - info['local_dt']).total_seconds() // 60), 0)
    status_line = (
        f"⏰ <b>{info['min_decade_start'].strftime('%H:%M')} – {info['min_decade_end'].strftime('%H:%M')} {tz_label}</b> "
        f"(осталось ~{rem_min} мин • пуст. {m_dec['empty']})"
    )
    lines = [
        "🚨 <b>[ДЕКАДА ГЭН — МИНУТНАЯ] 甲申 (庚)</b>",
        status_line,
        f"🔄 <code>{' '.join(m_dec['members'])}</code>\n",
        f"• 📅 День: <b>{info['gz_day']}</b> (Дек: {format_decade_label(d_dec, True, True)})",
        f"• ⏰ Час: <b>{info['gz_hour']}</b> (Дек: {format_decade_label(h_dec, True, True, 'ЧАСОВАЯ')})",
        f"• ⏱️ Сейчас 10м: <b>{info['gz_minute']}</b> ({m_dec['pos_in_xun']}/10)",
    ]
    return "\n".join(lines)


def build_geng_hour_decade_message(info, tz_label):
    d_dec = info['day_dec']
    h_dec = info['hour_dec']
    m_dec = info['min_dec']
    lines = [
        "🚨🔥 <b>[ДЕКАДА ГЭН — ЧАСОВАЯ] 甲申 (庚)</b>",
        f"⏰ <b>{info['hour_decade_start'].strftime('%d.%m %H:%M')} – {info['hour_decade_end'].strftime('%d.%m %H:%M')} {tz_label}</b> "
        f"(20 часов • пуст. {h_dec['empty']})",
        f"🔄 <code>{' '.join(h_dec['members'])}</code>\n",
        f"• 📅 День: <b>{info['gz_day']}</b> (Дек: {format_decade_label(d_dec, True, True)})",
        f"• ⏰ Сейчас час: <b>{info['gz_hour']}</b> ({h_dec['pos_in_xun']}/10)",
        f"• ⏱️ Минутная дек.: {format_decade_label(m_dec, True, True, 'МИНУТНАЯ')}",
    ]
    return "\n".join(lines)


def fetch_json(url, timeout=10):
    try:
        r = requests.get(url, timeout=timeout)
        if r.status_code == 200 and r.text and r.text.strip() != 'null':
            return r.json()
    except Exception as e:
        print(f"[AutoSignals] GET {url} error: {e}")
    return None


def resolve_telegram_credentials(rtdb_base, cfg, cli_token='', cli_chat_id=''):
    bot_token = (cli_token or os.environ.get('TELEGRAM_BOT_TOKEN') or cfg.get('botToken') or '').strip()
    chat_id = (cli_chat_id or os.environ.get('SIGNALS_CHAT_ID') or os.environ.get('CRON_CHAT_ID') or cfg.get('chatId') or '').strip()

    if not bot_token or not chat_id:
        tasks = fetch_json(f"{rtdb_base}/qimen_cron_tasks.json", timeout=10)
        if isinstance(tasks, dict):
            # Берем самые свежие настройки из задач Крона (приоритет последним по createdAt)
            sorted_tasks = sorted(
                [t for t in tasks.values() if isinstance(t, dict)],
                key=lambda x: str(x.get('createdAt', '')),
                reverse=True
            )
            for t in sorted_tasks:
                if not bot_token and t.get('botToken'):
                    bot_token = str(t['botToken']).strip()
                if not chat_id and t.get('chatId'):
                    chat_id = str(t['chatId']).strip()
                if bot_token and chat_id:
                    break
    return bot_token, chat_id


def evaluate_and_send(now_utc, cfg, state, bot_token, chat_id, dry_run=False, force_morning=False, force_now=False):
    tz_offset = cfg.get('tzOffset', -180)
    user_tz = get_tz_from_offset(tz_offset)
    tz_label = tz_short_label(tz_offset)
    now_local = now_utc.astimezone(user_tz).replace(tzinfo=None)

    quiet_start = cfg.get('quietStart', '21:00')
    quiet_end = cfg.get('quietEnd', '05:30')

    if not cfg.get('enabled', True) and not (force_morning or force_now):
        print("[AutoSignals] Auto-cron is disabled in config. Skipping.")
        return [], state

    if is_in_quiet_hours(now_local, quiet_start, quiet_end) and not (force_morning or force_now):
        print(f"[AutoSignals] Quiet hours ({quiet_start}-{quiet_end}), local={now_local.strftime('%H:%M')} {tz_label}. Sleeping.")
        return [], state

    rules = cfg.get('rules', {})
    sent_keys = dict(state.get('sent_keys') or {})
    history = list(state.get('history') or [])

    # Очищаем ключи старше 7 дней
    cutoff_utc = now_utc - timedelta(days=7)
    cleaned_keys = {}
    for k, ts_str in sent_keys.items():
        try:
            dt_k = datetime.fromisoformat(str(ts_str).replace('Z', '+00:00'))
            if dt_k >= cutoff_utc:
                cleaned_keys[k] = ts_str
        except Exception:
            cleaned_keys[k] = ts_str
    sent_keys = cleaned_keys

    info = calc_pillars_and_blocks(now_local)
    today_str = now_local.strftime('%Y-%m-%d')
    events_to_send = []  # list of (dedup_key, event_type, title, pillar, text)

    # 1. Утренняя сводка в 05:30 (1 раз в сутки)
    if force_morning or (rules.get('morningDigest', True) and state.get('last_morning_date') != today_str):
        m_text = build_morning_digest_message(now_local, tz_label, quiet_start, quiet_end)
        events_to_send.append((
            f"morning_{today_str}" if not force_morning else None,
            'morningDigest',
            f"Утренний обзор {now_local.strftime('%d.%m')} ({info['gz_day']})",
            info['gz_day'],
            m_text
        ))

    if force_now:
        events_to_send.append((
            None,
            'testNow',
            f"Тест момента {now_local.strftime('%H:%M')}",
            f"{info['gz_hour']} / {info['gz_minute']}",
            build_10m_message(info, tz_label, is_test=True)
        ))
    else:
        # 2. Часовой столп (2-часовка): Гэн (庚) или Дзя (甲)
        gz_hour = info['gz_hour']
        h_key = f"hour_{info['hour_start'].strftime('%Y-%m-%dT%H:%M')}"
        if not is_in_quiet_hours(info['hour_start'], quiet_start, quiet_end):
            want_h = (gz_hour[0] == '庚' and rules.get('gengHour', True)) or (gz_hour[0] == '甲' and rules.get('jiaHour', True))
            if want_h and h_key not in sent_keys:
                h_text = build_hour_message(info, tz_label)
                lbl = "Час ГЭН" if gz_hour[0] == '庚' else "Час ДЗЯ"
                events_to_send.append((h_key, 'hourPillar', f"{lbl} {gz_hour}", gz_hour, h_text))

        # 3. Отдельный алерт: Часовая Декада Гэн 甲申 (庚) (срабатывает в час старта 甲申 14:55–16:55)
        if info['hour_dec']['is_geng_decade'] and info['hour_dec']['pos_in_xun'] == 1 and rules.get('gengHourDecade', True):
            hd_key = f"geng_hour_dec_{info['hour_decade_start'].strftime('%Y-%m-%dT%H:%M')}"
            if hd_key not in sent_keys and not is_in_quiet_hours(info['hour_decade_start'], quiet_start, quiet_end):
                hd_text = build_geng_hour_decade_message(info, tz_label)
                events_to_send.append((hd_key, 'gengHourDecade', f"Часовая Декада Гэн 甲申(庚)", '甲申', hd_text))

        # 4. 10-минутный столп (刻盘): Гэн (庚) или Дзя (甲)
        gz_min = info['gz_minute']
        m_key = f"min_{info['min_start'].strftime('%Y-%m-%dT%H:%M')}"
        if not is_in_quiet_hours(info['min_start'], quiet_start, quiet_end):
            want_m = (gz_min[0] == '庚' and rules.get('geng10m', True)) or (gz_min[0] == '甲' and rules.get('jia10m', True))
            if want_m and m_key not in sent_keys:
                m_text = build_10m_message(info, tz_label)
                lbl = "10м ГЭН" if gz_min[0] == '庚' else "10м ДЗЯ"
                events_to_send.append((m_key, 'minutePillar', f"{lbl} {gz_min}", gz_min, m_text))

        # 5. Отдельный алерт: Минутная Декада Гэн 甲申 (庚)
        if info['min_dec']['is_geng_decade'] and rules.get('gengMinDecade', True):
            md_key = f"geng_min_dec_{info['min_decade_start'].strftime('%Y-%m-%dT%H:%M')}"
            rem_td = info['min_decade_end'] - now_local
            started_in_active = not is_in_quiet_hours(info['min_decade_start'], quiet_start, quiet_end)
            # Если началась незадолго до 05:30 и осталось >= 45 мин, тоже оповещаем в 05:30!
            if md_key not in sent_keys and (started_in_active or rem_td >= timedelta(minutes=45)):
                md_text = build_geng_minute_decade_message(info, tz_label)
                events_to_send.append((md_key, 'gengMinDecade', f"Минутная Декада Гэн 甲申(庚)", '甲申', md_text))

    sent_results = []
    for key, ev_type, title, pillar, text in events_to_send:
        if dry_run:
            print(f"\n--- [DRY-RUN] {ev_type} | key={key} ---")
            print(text)
            ok = True
        else:
            ok = send_telegram_message(bot_token, chat_id, text)

        if ok:
            if key:
                sent_keys[key] = now_utc.isoformat()
            if ev_type == 'morningDigest' and not force_morning:
                state['last_morning_date'] = today_str
            history.insert(0, {
                'time': now_utc.isoformat(),
                'localTime': now_local.strftime('%d.%m %H:%M'),
                'type': ev_type,
                'title': title,
                'pillar': pillar,
                'key': key or 'manual_test',
            })
            sent_results.append({'type': ev_type, 'title': title, 'key': key})

    state['sent_keys'] = sent_keys
    state['history'] = history[:40]
    state['last_run_utc'] = now_utc.isoformat()
    state['last_local'] = now_local.strftime('%Y-%m-%d %H:%M')
    return sent_results, state


def run_once(rtdb_base=DEFAULT_RTDB_BASE, cli_token='', cli_chat_id='', dry_run=False, force_morning=False, force_now=False):
    remote_cfg = fetch_json(f"{rtdb_base}/qimen_auto_cron/config.json", timeout=10)
    cfg = merge_config(remote_cfg)
    remote_state = fetch_json(f"{rtdb_base}/qimen_auto_cron/state.json", timeout=10) or {}
    if not isinstance(remote_state, dict):
        remote_state = {}

    bot_token, chat_id = resolve_telegram_credentials(rtdb_base, cfg, cli_token, cli_chat_id)
    now_utc = datetime.now(timezone.utc)

    sent_results, new_state = evaluate_and_send(
        now_utc, cfg, remote_state, bot_token, chat_id,
        dry_run=dry_run, force_morning=force_morning, force_now=force_now
    )

    if not dry_run:
        # Сохраняем обновленное состояние (и фиксируем последний успешный тик даже если без сигналов)
        try:
            requests.put(f"{rtdb_base}/qimen_auto_cron/state.json", json=new_state, timeout=10)
        except Exception as e:
            print(f"[AutoSignals] Failed to save state to Firebase: {e}")

    print(f"[AutoSignals] Done. Signals sent: {len(sent_results)}")
    return sent_results


def main():
    parser = argparse.ArgumentParser(description="Qimen Auto Signals Cron (Geng / Jia / Geng Decades)")
    parser.add_argument('--once', action='store_true', help="Run single check pass")
    parser.add_argument('--dry-run', action='store_true', help="Print alerts without sending Telegram or patching Firebase")
    parser.add_argument('--test-morning', action='store_true', help="Preview/send morning digest now")
    parser.add_argument('--test-now', action='store_true', help="Preview/send current moment alert now")
    parser.add_argument('--token', type=str, default='', help="Override Telegram Bot Token")
    parser.add_argument('--chat-id', type=str, default='', help="Override Telegram Chat ID")
    parser.add_argument('--rtdb-base', type=str, default=DEFAULT_RTDB_BASE, help="Firebase RTDB root URL")
    args = parser.parse_args()

    run_once(
        rtdb_base=args.rtdb_base.rstrip('/'),
        cli_token=args.token,
        cli_chat_id=args.chat_id,
        dry_run=args.dry_run,
        force_morning=args.test_morning,
        force_now=args.test_now,
    )


if __name__ == '__main__':
    main()
