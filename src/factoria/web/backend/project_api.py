"""HTTP transport for project resources, templates, diagnostics and recovery.

Authentication stays at the server boundary; each feature retains its project and
revision checks. No shell-specific handler imports.
"""

PROJECT_RESOURCE_ROUTES = frozenset(
    {
        "/api/config/status",
        "/api/config/preview",
        "/api/config/apply",
        "/api/project/relations",
        "/api/project/memory-review",
        "/api/project/mcp",
        "/api/project/memory-documents",
        "/api/resource/list",
        "/api/resource/preview",
        "/api/resource/apply",
        "/api/template/export",
        "/api/template/source",
        "/api/template/preview",
        "/api/template/apply",
    }
)


def handle_project_post(self, path: str) -> None:
    if path == "/api/project/mcp":
        from factoria.application.projects.mcp import manage_project_mcp

        if not 0 <= int(self.headers.get("Content-Length", "0")) <= 512 * 1024:
            raise ValueError("Solicitud MCP demasiado grande.")
        project = self._active_project()
        data = self._body()
        if project is None or data.get("project_path") != str(project):
            self._json({"error": "El proyecto seleccionado cambió. Vuelve a abrirlo."}, 409)
            return
        self._json(manage_project_mcp(project, data.get("provider"), data))
        return
    if path == "/api/project/memory-documents":
        from factoria.application.projects.memory_viewer import read_memory_documents

        if not 0 <= int(self.headers.get("Content-Length", "0")) <= 16384:
            raise ValueError("Solicitud de memoria demasiado grande")
        project = self._active_project()
        if project is None or self._body().get("project_path") != str(project):
            self._json({"error": "El proyecto seleccionado cambió. Vuelve a abrirlo."}, 409)
            return
        self._json(read_memory_documents(project))
        return
    if path == "/api/project/memory-review":
        from factoria.application.projects.memory_review import (
            MAX_REPORT_BYTES,
            review_memory,
            review_request,
        )

        if not 0 <= int(self.headers.get("Content-Length", "0")) <= MAX_REPORT_BYTES * 6 + 4096:
            raise ValueError("El informe de memoria supera el tamaño admitido")
        data = self._body()
        project = self._active_project()
        if project is None or data.get("project_path") != str(project):
            self._json({"error": "El proyecto cambió; vuelve a preparar el informe"}, 409)
            return
        if data.get("action") == "request":
            self._json({"request": review_request()})
            return
        if data.get("action") == "generate":
            from factoria.application.projects.memory_generation import generate_memory
            from factoria.ui.agent_tools import _load_agent_paths

            tool = data.get("tool")
            if not isinstance(tool, str):
                raise ValueError("Selecciona Codex u OpenCode para generar memoria.")
            try:
                result = generate_memory(project, tool, executable=_load_agent_paths().get(tool))
            except TimeoutError as exc:
                self._json({"error": str(exc)}, 504)
                return
            except ValueError as exc:
                self._json({"error": str(exc)}, 400)
                return
            if self._active_project() != project:
                self._json({"error": "El proyecto cambió durante el análisis"}, 409)
                return
            self._json(result)
            return
        if data.get("action") not in {"preview", "apply"}:
            raise ValueError("Acción de revisión desconocida")
        confirmed = data["action"] == "apply"
        result = review_memory(
            project, data.get("report"), confirmed=confirmed, token=data.get("revision")
        )
        self._json({**result, **({"state": self._editor_state()} if confirmed else {})})
        return
    if path in {"/api/config/status", "/api/config/preview", "/api/config/apply"}:
        if not 0 <= int(self.headers.get("Content-Length", "0")) <= 16384:
            raise ValueError("Solicitud demasiado grande")
        data = self._body()
        project = self._active_project()
        if project is None or data.get("project_path") != str(project):
            self._json({"error": "El proyecto cambió; volver a revisar"}, 409)
            return
        from factoria.application.projects.config_recovery import (
            config_status,
            preview_config,
            apply_config,
        )

        result = (
            config_status(project)
            if path.endswith("/status")
            else apply_config(
                project,
                data.get("action"),
                identifier=data.get("backup_id"),
                token=data.get("token"),
                confirmed=data.get("confirmed") is True,
            )
            if path.endswith("/apply")
            else preview_config(project, data.get("action"), data.get("backup_id"))
        )
        self._json({"ok": True, **result})
        return
    if path == "/api/project/relations":
        if not 0 <= int(self.headers.get("Content-Length", "0")) <= 16384:
            raise ValueError("Solicitud demasiado grande")
        data = self._body()
        project = self._active_project()
        if project is None or data.get("project_path") != str(project):
            self._json({"error": "El proyecto cambió; vuelve a cargar las relaciones"}, 409)
            return
        from factoria.application.projects.project_relations import project_relations

        self._json({"ok": True, **project_relations(project)})
        return
    if (
        path.startswith("/api/resource/")
        and not 0 <= int(self.headers.get("Content-Length", "0")) <= 16384
    ):
        raise ValueError("Solicitud de recurso demasiado grande o no válida")
    if (
        path.startswith("/api/template/")
        and not 0 <= int(self.headers.get("Content-Length", "0")) <= 1052672
    ):
        raise ValueError("Tamaño de plantilla no válido o superior al permitido")
    data = self._body()
    if path in {"/api/resource/list", "/api/resource/preview", "/api/resource/apply"}:
        from factoria.application.projects.resource_lifecycle import (
            resource_inventory,
            preview_resource,
            apply_resource,
            ResourceConflict,
        )

        project = self._active_project()
        if project is None or data.get("project_path") != str(project):
            self._json({"error": "El proyecto cambió; vuelve a revisar impacto"}, 409)
            return
        try:
            if path.endswith("/list"):
                result = resource_inventory(project)
            elif path.endswith("/preview"):
                result = preview_resource(project, data.get("request"))
            else:
                result = apply_resource(
                    project,
                    data.get("request"),
                    token=data.get("token"),
                    confirmed=data.get("confirmed") is True,
                )
            self._json({"ok": True, **result})
        except ResourceConflict as exc:
            self._json({"error": str(exc)}, 409)
        return
    if path == "/api/template/source":
        from factoria.application.projects.git_resources import download_resource, resource_template

        project = self._active_project()
        if project is None or data.get("project_path") != str(project):
            self._json({"error": "El proyecto seleccionado cambió"}, 409)
            return
        url = data.get("url", "")
        if not isinstance(url, str) or len(url) > 2048:
            raise ValueError("Enlace de GitHub no válido")
        filename, text = download_resource(url) if url else (
            data.get("filename"), data.get("text")
        )
        template = resource_template(
            filename, text, data.get("kind"), data.get("role"), data.get("identifier", "")
        )
        self._json({"template": template})
        return
    if path in {"/api/template/export", "/api/template/preview", "/api/template/apply"}:
        from factoria.application.projects.project_templates import (
            export_template,
            preview_template,
            apply_template,
            TemplateConflict,
        )

        project = self._active_project()
        if project is None or data.get("project_path") != str(project):
            self._json({"error": "El proyecto seleccionado cambió; vuelve a previsualizar"}, 409)
            return
        try:
            if path.endswith("/export"):
                result = {"template": export_template(project, data.get("name", ""), scope=data.get("scope"))}
            elif path.endswith("/preview"):
                result = preview_template(project, data.get("template"))
            else:
                result = apply_template(
                    project,
                    data.get("template"),
                    expected_token=data.get("token"),
                    confirmed=data.get("confirmed") is True,
                )
            self._json({"ok": True, **result})
        except TemplateConflict as exc:
            self._json({"error": str(exc)}, 409)
        return
