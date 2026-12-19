from __future__ import annotations

import json
import mimetypes
import sys
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, unquote, urlparse

from . import config as cfgmod
from .jobs import JobBusyError
from .rpfm import RpfmError, RpfmExternalStop
from .service import Workbench

MAX_BODY = 256 * 1024 * 1024


class HttpError(Exception):
    def __init__(self, status: int, message: str, code: str | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code


class Handler(BaseHTTPRequestHandler):
    server_version = "AttilaWorkbench/0.3"
    protocol_version = "HTTP/1.1"
    api = None  # 注入 Workbench

    def log_message(self, fmt, *args):
        # 安静一点；错误由 send_json 返回
        return

    def _send(self, status: int, body: bytes, ctype: str, headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if headers:
            for k, v in headers.items():
                self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, obj, status: int = 200, code: str | None = None):
        payload = obj if code is None else {"error": obj, "code": code}
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send(status, data, "application/json; charset=utf-8")

    def send_error_json(self, status: int, message: str, code: str | None = None):
        payload = {"error": message}
        if code:
            payload["code"] = code
        self.send_json(payload, status)

    def send_download(self, data: bytes, filename: str,
                      ctype: str = "application/octet-stream"):
        fallback = filename.encode("ascii", "replace").decode("ascii")
        fallback = fallback.replace('"', "_").replace("\r", "_").replace("\n", "_")
        self._send(200, data, ctype, {
            "Content-Disposition": "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (
                fallback, quote(filename),
            ),
        })

    def read_json(self):
        try:
            n = int(self.headers.get("Content-Length", "0") or 0)
        except ValueError:
            n = 0
        if n <= 0:
            return {}
        if n > MAX_BODY:
            raise HttpError(413, "请求体太大")
        raw = self.rfile.read(n)
        if not raw:
            return {}
        try:
            obj = json.loads(raw.decode("utf-8"))
        except Exception as e:
            raise HttpError(400, "JSON 解析失败：%s" % e)
        return obj

    # ---------- 静态文件 ----------

    def serve_static(self, path: str):
        rel = path.lstrip("/") or "index.html"
        if rel.endswith("/"):
            rel += "index.html"
        candidate = (cfgmod.WEB_DIR / rel).resolve()
        web_root = cfgmod.WEB_DIR.resolve()
        try:
            candidate.relative_to(web_root)
        except ValueError:
            self.send_error_json(404, "文件不存在")
            return
        if not candidate.is_file():
            self.send_error_json(404, "文件不存在")
            return
        ctype = mimetypes.guess_type(str(candidate))[0] or "application/octet-stream"
        if candidate.suffix == ".html":
            ctype = "text/html; charset=utf-8"
        elif candidate.suffix in (".js", ".mjs"):
            ctype = "application/javascript; charset=utf-8"
        elif candidate.suffix == ".css":
            ctype = "text/css; charset=utf-8"
        elif candidate.suffix == ".json":
            ctype = "application/json; charset=utf-8"
        self._send(200, candidate.read_bytes(), ctype)

    # ---------- 路由 ----------

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query, keep_blank_values=True)

        def q1(name, default=""):
            return qs.get(name, [default])[0]

        if not path.startswith("/api/"):
            self.serve_static(path)
            return
        try:
            wb = self.api
            if path == "/api/health":
                self.send_json({"ok": True, "app_version": cfgmod.APP_VERSION})
            elif path == "/api/overview":
                self.send_json(wb.overview())
            elif path == "/api/tables":
                self.send_json(wb.table_list(q1("q"), int(q1("limit", "100") or 100), int(q1("offset", "0") or 0)))
            elif path == "/api/table":
                self.send_json(wb.table_detail(q1("name")))
            elif path == "/api/table/rows":
                self.send_json(wb.table_rows(q1("name"), q1("q"), int(q1("limit", "100") or 100), int(q1("offset", "0") or 0)))
            elif path == "/api/table/history":
                self.send_json(wb.table_history(q1("name"), q1("row_key")))
            elif path == "/api/table/impact":
                self.send_json(wb.table_impact(q1("name"), q1("row_key"), int(q1("limit", "50") or 50)))
            elif path == "/api/table/column-values":
                self.send_json(wb.column_values(q1("name"), q1("column"), int(q1("limit", "200") or 200)))
            elif path == "/api/object-types":
                self.send_json(wb.object_types())
            elif path == "/api/campaigns":
                self.send_json(wb.campaigns())
            elif path == "/api/technology/tree":
                self.send_json(wb.technology_tree(q1("campaign"), q1("faction")))
            elif path == "/api/objects":
                self.send_json(wb.object_list(
                    q1("type"), q1("q"), int(q1("limit", "100") or 100), int(q1("offset", "0") or 0),
                    q1("project_id") or None))
            elif path == "/api/business/building-level/form-spec":
                self.send_json(wb.building_level_form_spec())
            elif path == "/api/business/unit/form-spec":
                self.send_json(wb.unit_create_form_spec())
            elif path == "/api/business/building-levels":
                self.send_json(wb.building_level_options(
                    q1("chain"), q1("exclude_chain"), q1("q"),
                    int(q1("limit", "200") or 200),
                ))
            elif path == "/api/business/effect-options":
                self.send_json(wb.effect_options(
                    q1("q"), q1("bundle_target"), q1("category"), q1("mode"),
                    q1("exclude_bundle_key"),
                    int(q1("limit", "200") or 200), int(q1("offset", "0") or 0),
                    q1("project_id") or None))
            elif path == "/api/business/effect-scope-options":
                self.send_json(wb.effect_scope_options(
                    q1("effect_key"), q1("bundle_target"), q1("mode") or "auto",
                    q1("category"),
                    int(q1("limit", "500") or 500), int(q1("offset", "0") or 0),
                    q1("project_id") or None))
            elif path == "/api/business/unit-ability-options":
                self.send_json(wb.unit_ability_options(
                    q1("unit_key"), q1("mode") or "similar",
                    q1("conditions", "category,class"), q1("q"),
                    int(q1("limit", "500") or 500), int(q1("offset", "0") or 0),
                    q1("project_id") or None))
            elif path == "/api/project/turn-options":
                self.send_json(wb.project_turn_options(
                    q1("project_id") or None, q1("type") or "unit", q1("q"),
                    int(q1("limit", "200") or 200)))
            elif path == "/api/object/row-form":
                self.send_json(wb.object_row_form(
                    q1("type"), q1("source_key") or None,
                ))
            elif path == "/api/object/effect-editor":
                self.send_json(wb.object_effect_editor(
                    q1("type") or "effects", q1("source_key") or None,
                ))
            elif path == "/api/object/advanced-fields":
                self.send_json(wb.object_advanced_fields(q1("type"), q1("key")))
            elif path == "/api/object":
                self.send_json(wb.object_detail(
                    q1("type"), q1("key"), q1("project_id") or None,
                    q1("campaign") or None,
                ))
            elif path == "/api/model/info":
                self.send_json(wb.object_model_info(
                    q1("type"), q1("key"), q1("row_key") or None,
                ))
            elif path == "/api/models":
                self.send_json(wb.model_asset_list(
                    q1("q"), q1("kind") or "", int(q1("limit", "100") or 100),
                    int(q1("offset", "0") or 0),
                ))
            elif path == "/api/model/cards":
                self.send_json(wb.model_card_list(
                    q1("q"), int(q1("limit", "500") or 500),
                ))
            elif path == "/api/unitcard/preview":
                self.send_json(wb.unit_card_preview(
                    q1("type") or "units", q1("key"), q1("row_key") or None,
                    q1("action") or "", q1("frame") or None,
                ))
            elif path == "/api/actions":
                self.send_json(wb.action_list(
                    q1("q"), int(q1("limit", "100") or 100), int(q1("offset", "0") or 0),
                ))
            elif path == "/api/action":
                self.send_json(wb.action_detail(q1("name")))
            elif path == "/api/startpos":
                self.send_json(wb.startpos_status(q1("campaign") or "main_attila"))
            elif path == "/api/model":
                self.send_json(wb.model_asset_detail(q1("path")))
            elif path == "/api/model/components":
                self.send_json(wb.model_component_options(
                    q1("slot"), q1("kind") or "vmd", q1("current") or "",
                    q1("q"), int(q1("limit", "200") or 200),
                    q1("all", "0") not in ("", "0", "false", "False"),
                ))
            elif path == "/api/model/preview":
                self.send_json(wb.model_preview(
                    q1("path"), q1("kind") or "",
                    q1("skin", "0") not in ("", "0", "false", "False"),
                ))
            elif path == "/api/projects":
                self.send_json(wb.projects_list())
            elif path == "/api/project":
                self.send_json(wb.project_detail(q1("id")))
            elif path == "/api/project/session":
                self.send_json(wb.project_session())
            elif path == "/api/loc":
                key_exact = q1("key_exact") or None
                self.send_json(wb.loc_list(q1("q"), int(q1("limit", "100") or 100), int(q1("offset", "0") or 0), key_exact))
            elif path == "/api/loc/history":
                self.send_json(wb.loc_history(q1("key")))
            elif path == "/api/resources":
                self.send_json(wb.resource_list(
                    q1("q"), q1("type") or "", int(q1("limit", "100") or 100),
                    int(q1("offset", "0") or 0)))
            elif path == "/api/resource":
                self.send_json(wb.resource_preview(q1("path")))
            elif path == "/api/resource/raw":
                data, filename = wb.resource_raw(q1("path"))
                self.send_download(data, filename, mimetypes.guess_type(filename)[0] or "application/octet-stream")
            elif path == "/api/ui/status":
                self.send_json(wb.ui_status())
            elif path == "/api/ui/xml":
                self.send_json(wb.ui_to_xml(q1("path")))
            elif path == "/api/layers":
                self.send_json(wb.layers())
            elif path == "/api/snapshots/import-options":
                self.send_json(wb.import_options())
            elif path == "/api/mods":
                self.send_json(wb.mods_list())
            elif path == "/api/snapshots":
                self.send_json(wb.snapshots())
            elif path == "/api/relations":
                self.send_json(wb.relations_list(
                    q1("table") or None, q1("q"), q1("kind") or None,
                    int(q1("limit", "200") or 200), int(q1("offset", "0") or 0)))
            elif path == "/api/config":
                self.send_json(wb.config())
            elif path == "/api/rpfm/status":
                self.send_json(wb.rpfm_status())
            elif path == "/api/fs/list":
                self.send_json(wb.list_fs(q1("path"), q1("files", "1") != "0"))
            elif path == "/api/jobs/latest":
                self.send_json({"job": wb.latest_job()})
            elif path.startswith("/api/jobs/"):
                self.send_json({"job": wb.job(unquote(path[len("/api/jobs/"):]))})
            else:
                self.send_error_json(404, "未知接口：%s" % path)
        except KeyError as e:
            self.send_error_json(404, str(e.args[0]) if e.args else "找不到对象")
        except FileNotFoundError as e:
            self.send_error_json(404, str(e))
        except PermissionError as e:
            self.send_error_json(403, str(e))
        except ValueError as e:
            self.send_error_json(400, str(e))
        except RpfmExternalStop as e:
            self.send_error_json(409, str(e), "confirm_external_stop")
        except RpfmError as e:
            self.send_error_json(500, str(e))
        except Exception as e:
            traceback.print_exc()
            self.send_error_json(500, "服务器错误：%s" % e)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            wb = self.api
            body = self.read_json()
            if path == "/api/snapshots/import":
                job = wb.import_start(body.get("official_packs"), body.get("mod_paths"))
                self.send_json({"job": job.to_dict(), "id": job.id})
            elif path == "/api/export-dir/open":
                self.send_json(wb.open_export_dir())
            elif path == "/api/mods":
                self.send_json(wb.mods_save(body.get("paths")))
            elif path == "/api/snapshots/activate":
                self.send_json(wb.activate_snapshot(str(body.get("id", ""))))
            elif path == "/api/rpfm/start":
                self.send_json(wb.rpfm_start())
            elif path == "/api/rpfm/stop":
                self.send_json(wb.rpfm_stop(bool(body.get("allow_external", False))))
            elif path == "/api/relations/annotate":
                self.send_json(wb.annotate_relation(str(body.get("id", "")), body))
            elif path == "/api/relations/implicit":
                self.send_json(wb.add_implicit_relation(body))
            elif path == "/api/relations/implicit/delete":
                self.send_json(wb.delete_implicit_relation(str(body.get("id", ""))))
            elif path == "/api/projects":
                self.send_json(wb.project_create(
                    str(body.get("name", "")), str(body.get("output_pack_name", "")),
                    body.get("snapshot_id") or None))
            elif path == "/api/project/duplicate":
                self.send_json(wb.project_duplicate(
                    str(body.get("source_id", "")), str(body.get("name", "")),
                    str(body.get("output_pack_name", ""))))
            elif path == "/api/project/session/open":
                self.send_json(wb.project_open(
                    str(body.get("project_id", "")), body.get("layer_id")))
            elif path == "/api/project/session/close":
                self.send_json(wb.project_close(
                    str(body.get("project_id", "")) or None))
            elif path == "/api/project/session/layer":
                self.send_json(wb.project_set_edit_layer(
                    str(body.get("project_id", "")), body.get("layer_id")))
            elif path == "/api/project/layers":
                self.send_json(wb.project_add_layer(str(body.get("project_id", "")), body))
            elif path == "/api/project/layers/toggle":
                self.send_json(wb.project_toggle_layer(
                    str(body.get("project_id", "")), body.get("layer_id"), bool(body.get("enabled", True))))
            elif path == "/api/project/layers/revert":
                self.send_json(wb.project_revert_layer(
                    str(body.get("project_id", "")), body.get("layer_id")))
            elif path == "/api/project/changes":
                self.send_json(wb.project_add_changes(
                    str(body.get("project_id", "")), body.get("layer_id"), body.get("changes"),
                    note=body.get("note")))
            elif path == "/api/project/changes/remove":
                self.send_json(wb.project_remove_change(
                    str(body.get("project_id", "")), body.get("change_id")))
            elif path == "/api/project/operations/remove":
                self.send_json(wb.project_remove_operation(
                    str(body.get("project_id", "")), body.get("operation_id")))
            elif path == "/api/project/file-changes":
                self.send_json(wb.project_add_file_changes(
                    str(body.get("project_id", "")), body.get("layer_id"),
                    body.get("files") if isinstance(body.get("files"), list) else [],
                    body.get("operation") if isinstance(body.get("operation"), dict) else None,
                    note=body.get("note")))
            elif path == "/api/ui/save":
                self.send_json(wb.ui_save(
                    str(body.get("path", "")), str(body.get("xml", "")), note=body.get("note")))
            elif path == "/api/project/export":
                self.send_json(wb.project_export(
                    str(body.get("project_id", "")), bool(body.get("ignore_errors", False))))
            elif path == "/api/project/import-pack":
                self.send_json(wb.project_import_pack(
                    str(body.get("project_id", "")), str(body.get("path", ""))))
            elif path == "/api/startpos/validate":
                self.send_json(wb.startpos_validate(
                    str(body.get("pack_path", "")), str(body.get("campaign", "main_attila"))))
            elif path == "/api/startpos/extract-source":
                self.send_json(wb.startpos_extract_source(
                    str(body.get("campaign", "main_attila"))))
            elif path == "/api/startpos/inspect-source":
                self.send_json(wb.startpos_source_inspect(
                    str(body.get("pack_path", "")), str(body.get("campaign", "main_attila"))))
            elif path == "/api/startpos/clone-faction":
                self.send_json(wb.startpos_clone_faction(
                    str(body.get("pack_path", "")), str(body.get("campaign", "main_attila")),
                    str(body.get("source_faction", "")), str(body.get("faction", "")),
                    str(body.get("target_region", "")), str(body.get("faction_id", "")),
                ))
            elif path == "/api/startpos/start":
                self.send_json(wb.startpos_start(
                    str(body.get("pack_path", "")), str(body.get("campaign", "main_attila"))))
            elif path == "/api/startpos/collect":
                self.send_json(wb.startpos_collect(str(body.get("campaign", ""))))
            elif path == "/api/startpos/cancel":
                self.send_json(wb.startpos_cancel())
            elif path == "/api/startpos/import":
                self.send_json(wb.startpos_import(
                    str(body.get("campaign", "")), note=body.get("note")))
            elif path == "/api/pack/inspect":
                self.send_json(wb.pack_inspect(str(body.get("path", ""))))
            elif path == "/api/pack/merge":
                self.send_json(wb.pack_merge(
                    body.get("paths"), str(body.get("output_name", ""))))
            elif path == "/api/object/row/add":
                self.send_json(wb.object_row_add(
                    str(body.get("type", "")),
                    body.get("values") if isinstance(body.get("values"), dict) else {},
                    note=body.get("note"),
                ))
            elif path == "/api/object/row/clone":
                self.send_json(wb.object_row_clone(
                    str(body.get("type", "")), str(body.get("source_key", "")),
                    body.get("values") if isinstance(body.get("values"), dict) else {},
                    note=body.get("note"),
                ))
            elif path == "/api/object/effect/save":
                self.send_json(wb.object_effect_save(body))
            elif path == "/api/object/change":
                self.send_json(wb.object_field_change(
                    body.get("project_id") or None, body.get("layer_id"),
                    str(body.get("type", "")), str(body.get("key", "")),
                    str(body.get("field_id", "")), body.get("new_value"),
                    note=body.get("note")))
            elif path == "/api/object/advanced-fields":
                self.send_json(wb.object_advanced_fields_change(
                    str(body.get("type", "")), str(body.get("key", "")),
                    body.get("values") if isinstance(body.get("values"), dict) else {},
                    note=body.get("note"),
                ))
            elif path == "/api/object/section/change":
                self.send_json(wb.object_section_change(
                    str(body.get("type", "")), str(body.get("key", "")),
                    str(body.get("section_id", "")), str(body.get("action", "")),
                    body.get("row_key"), body.get("target_key"),
                    body.get("values") if isinstance(body.get("values"), dict) else {},
                    note=body.get("note"),
                ))
            elif path == "/api/business/faction/add-building-chain":
                self.send_json(wb.faction_add_building_chain(
                    str(body.get("faction", "")), str(body.get("chain", "")),
                    str(body.get("campaign", "")), note=body.get("note"),
                ))
            elif path == "/api/business/faction/clone":
                self.send_json(wb.faction_clone(
                    str(body.get("source_faction", "")), str(body.get("faction", "")),
                    str(body.get("display_name", "")), str(body.get("screen_adjective", "")),
                    note=body.get("note"),
                ))
            elif path == "/api/business/building-chain/add-building":
                self.send_json(wb.building_chain_add_building(
                    str(body.get("chain", "")), str(body.get("mode", "")),
                    body, note=body.get("note"),
                ))
            elif path == "/api/business/building-chain/clone":
                self.send_json(wb.building_chain_clone(
                    str(body.get("source_chain", "")), str(body.get("chain", "")),
                    str(body.get("display_name", "")), str(body.get("level_prefix", "")),
                    note=body.get("note"),
                ))
            elif path == "/api/business/unit/create":
                self.send_json(wb.unit_create(body, note=body.get("note")))
            elif path == "/api/model/slot/apply":
                self.send_json(wb.model_slot_apply(
                    str(body.get("type", "")), str(body.get("key", "")),
                    str(body.get("row_key", "")), body.get("slot_path"),
                    str(body.get("kind", "vmd")), str(body.get("old_path", "")),
                    str(body.get("new_path", "")), bool(body.get("apply_all", False)),
                    str(body.get("new_variant_name", "")), note=body.get("note"),
                ))
            elif path == "/api/model/slot/plan":
                self.send_json(wb.model_slot_apply(
                    str(body.get("type", "")), str(body.get("key", "")),
                    str(body.get("row_key", "")), body.get("slot_path"),
                    str(body.get("kind", "vmd")), str(body.get("old_path", "")),
                    str(body.get("new_path", "")), bool(body.get("apply_all", False)),
                    str(body.get("new_variant_name", "")), note=None, plan_only=True,
                ))
            elif path in ("/api/model/slots/apply", "/api/model/slots/plan"):
                self.send_json(wb.model_slots_apply(
                    str(body.get("type", "")), str(body.get("key", "")),
                    str(body.get("row_key", "")),
                    body.get("changes") if isinstance(body.get("changes"), list) else [],
                    bool(body.get("apply_all", False)),
                    str(body.get("new_variant_name", "")),
                    note=body.get("note"), plan_only=path.endswith("/plan"),
                ))
            elif path == "/api/model/variant/apply":
                self.send_json(wb.model_variant_apply(
                    str(body.get("type", "")), str(body.get("key", "")),
                    str(body.get("row_key", "")), str(body.get("new_variant", "")),
                    bool(body.get("apply_all", False)), note=body.get("note"),
                ))
            elif path == "/api/model/card/apply":
                self.send_json(wb.model_card_apply(
                    str(body.get("type", "")), str(body.get("key", "")),
                    str(body.get("row_key", "")), str(body.get("new_card", "")),
                    bool(body.get("apply_all", False)), note=body.get("note"),
                ))
            elif path == "/api/unitcard/save":
                self.send_json(wb.unit_card_save(
                    str(body.get("type", "")), str(body.get("key", "")),
                    str(body.get("row_key", "")), str(body.get("card_key", "")),
                    str(body.get("png_base64", "")), bool(body.get("apply_all", False)),
                    note=body.get("note"),
                ))
            elif path == "/api/unitcard/render":
                self.send_json(wb.unit_card_render(
                    str(body.get("glb_base64", "")), str(body.get("unit_key", "")),
                    str(body.get("row_key", "")) or None,
                    int(body.get("width", 512) or 512),
                    int(body.get("samples", 48) or 48),
                    bool(body.get("use_masks", True)),
                    str(body.get("lighting") or "official"),
                ))
            elif path == "/api/action/unit/apply":
                self.send_json(wb.action_assign(
                    str(body.get("land_unit", "")), str(body.get("new_animation", "")),
                    note=body.get("note"),
                ))
            elif path == "/api/action/table/create":
                self.send_json(wb.action_create_table(
                    str(body.get("name", "")), str(body.get("mount_type", "")),
                    body.get("recipe") if isinstance(body.get("recipe"), dict) else {},
                    str(body.get("mount_table", "")), str(body.get("land_unit", "")),
                    bool(body.get("assign", False)), note=body.get("note"),
                ))
            elif path == "/api/model/rename":
                self.send_json(wb.model_rename(
                    str(body.get("path", "")), str(body.get("new_name", "")),
                    note=body.get("note"),
                ))
            elif path == "/api/object/export":
                filename, data = wb.object_export_xlsx(
                    str(body.get("type", "")), body.get("key") or None,
                    str(body.get("q", "")), bool(body.get("include_sections", True)),
                    body.get("project_id") or None, body.get("campaign") or None,
                )
                self.send_download(
                    data, filename,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            elif path == "/api/project/business-operation":
                self.send_json(wb.project_business_operation(
                    str(body.get("project_id", "")), str(body.get("operation", "")),
                    body.get("params") if isinstance(body.get("params"), dict) else {},
                    note=body.get("note")))
            elif path == "/api/project/rebase":
                self.send_json(wb.project_rebase(
                    str(body.get("project_id", "")), body.get("snapshot_id") or None))
            elif path == "/api/project/verify-export":
                self.send_json(wb.project_verify_export(
                    str(body.get("project_id", "")), body.get("export_id"),
                    bool(body.get("save_snapshot", False))))
            elif path == "/api/dictionary/import":
                self.send_json(wb.import_dictionary(body))
            else:
                self.send_error_json(404, "未知接口：%s" % path)
        except JobBusyError as e:
            self.send_error_json(409, str(e), "job_busy")
        except KeyError as e:
            self.send_error_json(404, str(e.args[0]) if e.args else "找不到对象")
        except FileNotFoundError as e:
            self.send_error_json(404, str(e))
        except ValueError as e:
            self.send_error_json(400, str(e))
        except RpfmExternalStop as e:
            self.send_error_json(409, str(e), "confirm_external_stop")
        except RpfmError as e:
            self.send_error_json(500, str(e))
        except RuntimeError as e:
            self.send_error_json(409, str(e))
        except Exception as e:
            traceback.print_exc()
            self.send_error_json(500, "服务器错误：%s" % e)

    def do_PUT(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            wb = self.api
            body = self.read_json()
            if path == "/api/config":
                self.send_json(wb.save_config(body))
            elif path.startswith("/api/dictionary/"):
                table = unquote(path[len("/api/dictionary/"):])
                self.send_json(wb.save_dictionary(table, body if isinstance(body, dict) else {}))
            else:
                self.send_error_json(404, "未知接口：%s" % path)
        except KeyError as e:
            self.send_error_json(404, str(e.args[0]) if e.args else "找不到对象")
        except FileNotFoundError as e:
            self.send_error_json(404, str(e))
        except ValueError as e:
            self.send_error_json(400, str(e))
        except Exception as e:
            traceback.print_exc()
            self.send_error_json(500, "服务器错误：%s" % e)

    def do_DELETE(self):
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            wb = self.api
            if path.startswith("/api/snapshots/"):
                sid = unquote(path[len("/api/snapshots/"):])
                self.send_json(wb.delete_snapshot(sid))
            elif path.startswith("/api/projects/"):
                pid = unquote(path[len("/api/projects/"):])
                self.send_json(wb.project_delete(pid))
            else:
                self.send_error_json(404, "未知接口：%s" % path)
        except KeyError as e:
            self.send_error_json(404, str(e.args[0]) if e.args else "找不到对象")
        except FileNotFoundError as e:
            self.send_error_json(404, str(e))
        except ValueError as e:
            self.send_error_json(400, str(e))
        except Exception as e:
            traceback.print_exc()
            self.send_error_json(500, "服务器错误：%s" % e)


class Server(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    import argparse
    ap = argparse.ArgumentParser(description="Attila 数据工作台")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args()
    cfgmod.ensure_dirs()
    Handler.api = Workbench()
    httpd = Server((args.host, args.port), Handler)
    print("Attila 数据工作台：http://%s:%d/" % (args.host, args.port), flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
