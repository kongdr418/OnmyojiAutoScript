# This Python file uses the following encoding: utf-8
"""Read-only live scroll snapshot via Frida for MuMu & Redroid.

Runs directly inside OAS without any external helper service. If Frida or
frida-server is unavailable on the device, returns ``None`` so OAS gracefully
falls back to host memory scanning.
"""
from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from typing import Any

from module.logger import logger
from module.scrolls.client import fragment_counts, progress_rows

_OUT_FILE = '/data/local/tmp/oas_scroll_snap.json'
_FRIDA_BIN = '/data/local/tmp/.sysd/logd_svc'
_FRIDA_PROC = 'logd_svc'
_FRIDA_REMOTE_PORT = 31942

_AGENT_JS = r"""
var MOD = 'libclient.so';
var mod = Process.findModuleByName(MOD);
if (mod === null) {
  send({t: 'fatal', why: 'module_not_found'});
} else {
  var pRun = mod.findExportByName('PyRun_SimpleString');
  var pEnsure = mod.findExportByName('PyGILState_Ensure');
  var pRelease = mod.findExportByName('PyGILState_Release');
  if (!pRun || !pEnsure || !pRelease) {
    send({t: 'fatal', why: 'exports_missing'});
  } else {
    var fRun = new NativeFunction(pRun, 'int', ['pointer']);
    var fEnsure = new NativeFunction(pEnsure, 'int', []);
    var fRelease = new NativeFunction(pRelease, 'void', ['int']);
    var codeBuf = Memory.allocUtf8String(CODE_JSON);
    var cb = new NativeCallback(function (arg) {
      try {
        var g = fEnsure();
        var rc = fRun(codeBuf);
        fRelease(g);
        send({t: 'ran', rc: rc});
      } catch (e) {
        send({t: 'err', msg: e.message});
      }
      return ptr(0);
    }, 'pointer', ['pointer']);
    var pcreate = null;
    try { pcreate = Module.getGlobalExportByName('pthread_create'); } catch (e) {}
    if (pcreate === null) {
      try { pcreate = Process.getModuleByName('libc.so').getExportByName('pthread_create'); } catch (e) {}
    }
    if (pcreate === null) {
      send({t: 'fatal', why: 'pthread_create_not_found'});
    } else {
      var pthread_create = new NativeFunction(pcreate, 'int', ['pointer', 'pointer', 'pointer', 'pointer']);
      var tid = Memory.alloc(16);
      var rc = pthread_create(tid, ptr(0), cb, ptr(0));
      send({t: 'spawned', rc: rc});
    }
  }
}
"""

_PROBE_PY = r"""
import gc, json, os, sys, time
OUT = __OUT__
WANT = __WANT__
EXP_ROLE = __EXP_ROLE__
EXP_SRV = __EXP_SRV__
EXP_NAME = __EXP_NAME__

def _globals():
    try:
        c = sys.modules.get('com.const')
        g = getattr(c, 'Globals', None) if c is not None else None
    except Exception:
        g = None
    return g if g is not None else sys.modules.get('Globals')

res = {'ts': time.time(), 'identity': {}, 'items': {}, 'progress': None, 'rankings': {}, 'err': None}
try:
    g = _globals()
    p1 = getattr(g, 'player1', None) if g is not None else None
    if g is None or p1 is None:
        res['err'] = 'player1_missing'
    else:
        pd = getattr(p1, '__dict__', None) or {}
        role_id = ''
        for k in ('avatarId', 'avatar_id', 'user_id', 'id', 'uid'):
            v = pd.get(k) if k in pd else getattr(p1, k, None)
            if v is not None and str(v).strip():
                role_id = str(v).strip()
                break
        server_id = ''
        for k in ('serverid', 'server_id', 'hostnum', 'sid'):
            v = pd.get(k) if k in pd else getattr(p1, k, None)
            if v is not None and str(v).strip():
                server_id = str(v).strip()
                break
        name = ''
        for k in ('name', 'nickname', 'nick'):
            v = pd.get(k) if k in pd else getattr(p1, k, None)
            if v is not None and str(v).strip():
                name = str(v).strip()
                break
        res['identity'] = {'role_id': role_id, 'server_id': server_id, 'name': name}

        if role_id and EXP_ROLE:
            mismatch = (role_id != EXP_ROLE)
        elif name and EXP_NAME:
            mismatch = (name != EXP_NAME)
        elif server_id and EXP_SRV:
            mismatch = (server_id != EXP_SRV)
        else:
            mismatch = False

        if mismatch:
            res['role_mismatch'] = True
        else:
            cur = pd.get('currency')
            if isinstance(cur, dict):
                for key in WANT:
                    sk = str(key)
                    for k in (sk, key, int(key) if sk.isdigit() else None):
                        if k is not None and k in cur:
                            res['items'][sk] = cur[k]
                            break
            try:
                for obj in gc.get_objects():
                    if isinstance(obj, dict):
                        si = obj.get('serverInfo') if 'serverInfo' in obj else None
                        ud = obj.get('unlockDonation') if 'unlockDonation' in obj else None
                        svc = obj.get('oldRankListParam')
                        rinfo = obj.get('rankInfo')
                    elif hasattr(obj, 'serverInfo') and hasattr(obj, 'unlockDonation'):
                        si = getattr(obj, 'serverInfo', None)
                        ud = getattr(obj, 'unlockDonation', None)
                        svc = getattr(obj, 'oldRankListParam', None)
                        rinfo = getattr(obj, 'rankInfo', None)
                    else:
                        continue
                    if isinstance(si, dict) and si and isinstance(ud, (int, float)) and ud > 0:
                        res['progress'] = {
                            'server_info': {str(k): {'score': v.get('score')} if isinstance(v, dict) else v for k, v in si.items()},
                            'total_score': ud,
                        }
                        if isinstance(svc, str) and svc.startswith('pic_') and isinstance(rinfo, list) and rinfo:
                            scores = [e.get('score') for e in rinfo if isinstance(e, dict) and 'score' in e]
                            if scores:
                                res['rankings'][svc[4:]] = scores
                        break
            except Exception:
                pass
except Exception as exc:
    res['err'] = str(exc)

try:
    tmp = OUT + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(res, f)
    os.replace(tmp, OUT)
    os.chmod(OUT, 0o644)
except Exception:
    pass
"""


def _su_shell(adb_dev, cmd: str) -> str:
    quoted = cmd.replace("'", "'\\''")
    for tpl in (f"su -c '{quoted}'", f"su 0 sh -c '{quoted}'", cmd):
        try:
            out = adb_dev.shell(tpl, timeout=8) or ''
            if 'invalid uid' not in out.lower() and 'not found' not in out.lower():
                return out
        except Exception:
            continue
    return ''


def _stop_frida_daemon(adb_dev) -> None:
    _su_shell(adb_dev, f'killall -9 {_FRIDA_PROC} frida-server frida-server2 re.frida.helper 2>/dev/null; pkill -9 -x {_FRIDA_PROC} 2>/dev/null; true')


def _ensure_frida_ready(adb_dev) -> tuple[int | None, bool]:
    """按需拉起改名后的服务端（仅监听 127.0.0.1:31942），返回 (local_port, started_by_us)。"""
    # 自动清理旧版原名进程与残留路径
    _su_shell(adb_dev, 'killall -9 frida-server frida-server2 re.frida.helper 2>/dev/null; true')
    has_bin = (_su_shell(adb_dev, f'[ -f {_FRIDA_BIN} ] && echo YES || echo NO') or '').strip().endswith('YES')
    if not has_bin:
        legacy = (_su_shell(adb_dev, 'ls /data/local/tmp/frida-server* 2>/dev/null | head -n 1') or '').strip()
        if legacy.startswith('/'):
            legacy = legacy.splitlines()[0].strip()
            _su_shell(adb_dev, f'mkdir -p /data/local/tmp/.sysd && mv {legacy} {_FRIDA_BIN} && chmod 755 {_FRIDA_BIN} && rm -f /data/local/tmp/frida-server* /data/local/tmp/frida.log 2>/dev/null')
            has_bin = (_su_shell(adb_dev, f'[ -f {_FRIDA_BIN} ] && echo YES || echo NO') or '').strip().endswith('YES')
    if not has_bin:
        return None, False

    pids = (_su_shell(adb_dev, f'pidof {_FRIDA_PROC}') or '').strip()
    started_by_us = False
    if not pids:
        _su_shell(adb_dev, f'chmod 755 {_FRIDA_BIN}; nohup {_FRIDA_BIN} -l 127.0.0.1:{_FRIDA_REMOTE_PORT} </dev/null >/dev/null 2>&1 &')
        for _ in range(8):
            time.sleep(0.25)
            pids = (_su_shell(adb_dev, f'pidof {_FRIDA_PROC}') or '').strip()
            if pids:
                started_by_us = True
                break
    if not pids:
        return None, False
    try:
        return int(adb_dev.forward_port(_FRIDA_REMOTE_PORT)), started_by_us
    except Exception:
        if started_by_us:
            _stop_frida_daemon(adb_dev)
        return None, False


def _game_pid(adb_dev, package: str) -> int | None:
    if package and package != 'auto':
        out = (adb_dev.shell(f'pidof {package}', timeout=5) or '').strip()
        for tok in out.split():
            if tok.isdigit():
                return int(tok)
    out = (adb_dev.shell('pidof com.netease.onmyoji.wyzymnqsd_cps com.netease.onmyoji', timeout=5) or '').strip()
    for tok in out.split():
        if tok.isdigit():
            return int(tok)
    return None


def query_live_scrolls(device, activity, record: dict, cached_result: dict | None = None) -> dict[str, Any] | None:
    try:
        import frida  # type: ignore
    except Exception:
        return None

    started_by_us = False
    try:
        adb_dev = device.adb_client.device(serial=device.serial)
        pid = _game_pid(adb_dev, getattr(device, 'package', ''))
        if not pid:
            return None
        local_port, started_by_us = _ensure_frida_ready(adb_dev)
        if not local_port:
            return None
    except Exception as exc:
        logger.debug(f'[ScrollFrida] 设备准备跳过: {exc}')
        return None

    account = record.get('account') or {}
    rec_id = record.get('identity') or {}
    exp_role = str(account.get('user_id') or rec_id.get('role_id') or '').strip()
    exp_srv = str(account.get('serverid') or rec_id.get('server_id') or '').strip()
    exp_name = str(rec_id.get('name') or '').strip()
    want_ids = [str(v) for v in (activity.fragment_ids or {}).values()]
    pids = [str(p) for p in sorted(activity.painting_ids, key=lambda v: int(v))]

    probe_code = (
        _PROBE_PY
        .replace('__OUT__', repr(_OUT_FILE))
        .replace('__WANT__', json.dumps(want_ids))
        .replace('__EXP_ROLE__', repr(exp_role))
        .replace('__EXP_SRV__', repr(exp_srv))
        .replace('__EXP_NAME__', repr(exp_name))
    )
    wrapped = (
        "(lambda _c: (lambda _ns: exec(compile(_c, '<oas_scroll>', 'exec'), _ns, _ns))"
        "({'__name__': '__main__'}))(" + repr(probe_code) + ")\n"
    )

    _su_shell(adb_dev, f'rm -f {_OUT_FILE}')
    sess = None
    script = None
    try:
        fdev = frida.get_device_manager().add_remote_device(f'127.0.0.1:{local_port}')
        sess = fdev.attach(pid)
        done = threading.Event()
        fatal = [None]

        def _on_msg(msg, _data):
            if msg.get('type') == 'send':
                pl = msg.get('payload') or {}
                if pl.get('t') in ('ran', 'err', 'fatal'):
                    if pl.get('t') == 'fatal':
                        fatal[0] = pl
                    done.set()

        script = sess.create_script(_AGENT_JS.replace('CODE_JSON', json.dumps(wrapped)))
        script.on('message', _on_msg)
        script.load()
        done.wait(3.0)
        if fatal[0]:
            logger.debug(f'[ScrollFrida] 探针不可用: {fatal[0]}')
            return None
    except Exception as exc:
        logger.debug(f'[ScrollFrida] Frida 附加跳过: {exc}')
        return None
    finally:
        for obj, fn in ((script, 'unload'), (sess, 'detach')):
            if obj is not None:
                try:
                    getattr(obj, fn)()
                except Exception:
                    pass
        if started_by_us:
            try:
                _stop_frida_daemon(adb_dev)
            except Exception:
                pass

    raw = (_su_shell(adb_dev, f'cat {_OUT_FILE} 2>/dev/null') or '').strip()
    if not raw.startswith('{'):
        return None
    try:
        detail = json.loads(raw)
    except Exception:
        return None

    live_id = detail.get('identity') or {}
    act_role = str(live_id.get('role_id') or '').strip()
    act_srv = str(live_id.get('server_id') or '').strip()
    act_name = str(live_id.get('name') or '').strip()
    if detail.get('role_mismatch'):
        logger.info(f'[ScrollFrida] 在线角色({act_name or act_role}@{act_srv})与所选({exp_name or exp_role}@{exp_srv})不同，转凭证离线查询')
        return {'_role_mismatch': True}

    items = detail.get('items') or {}
    inventory = fragment_counts(items, activity.fragment_ids)
    if inventory is None:
        return None

    now_str = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    rows = []
    progress = detail.get('progress')
    if isinstance(progress, dict) and progress.get('server_info'):
        try:
            rows = progress_rows(progress, activity)
        except Exception as exc:
            logger.warning(f'[ScrollFrida] 解析绘卷进度失败: {exc}')
    if not rows:
        if isinstance(cached_result, dict) and activity.matches(cached_result) and cached_result.get('scrolls'):
            rows = cached_result['scrolls']
        else:
            for ordinal, p in enumerate(pids, 1):
                rows.append({'scroll': ordinal, 'painting_id': p, 'score': 0, 'percent': 0.0})

    cached_by_pid = {}
    if isinstance(cached_result, dict) and activity.matches(cached_result):
        for crow in (cached_result.get('scrolls') or []):
            cpid = str(crow.get('painting_id') or '')
            if cpid:
                cached_by_pid[cpid] = crow

    rankings = detail.get('rankings') or {}
    for row in rows:
        p = str(row.get('painting_id') or '')
        scores = rankings.get(p)
        if isinstance(scores, list) and scores:
            row['rankings'] = [{'rank': idx, 'score': sc} for idx, sc in enumerate(scores, 1)]
            row['rank_20_score'] = scores[19] if len(scores) >= 20 else None
            row['rank_100_score'] = scores[99] if len(scores) >= 100 else None
            row['rank_source'] = 'game_cache'
            row['rank_queried_at'] = now_str
        elif p in cached_by_pid:
            for k in ('rankings', 'rank_20_score', 'rank_100_score', 'rank_source', 'rank_queried_at'):
                if k in cached_by_pid[p] and cached_by_pid[p][k] is not None:
                    row[k] = cached_by_pid[p][k]
            if row.get('rank_20_score') is not None and row.get('rank_100_score') is not None:
                row['rank_source'] = 'game_cache'

    logger.info(f'[ScrollFrida] 实时读取绘卷成功 ({device.serial}): {inventory}')
    return {
        'identity': {
            'role_id': exp_role,
            'server_id': exp_srv,
            'name': exp_name or act_name,
            'server_name': rec_id.get('server_name', ''),
        },
        'source': 'game_memory',
        'freshness': 'client_cache',
        'queried_at': now_str,
        'scrolls': rows,
        'inventory': inventory,
        'activity': activity.metadata(),
        'warnings': [],
    }
