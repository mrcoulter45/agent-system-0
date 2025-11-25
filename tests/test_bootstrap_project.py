from pathlib import Path


def test_detect_repo_root_returns_parent(bootstrap_module, tmp_path):
    agent_dir = tmp_path / "agent-system"
    agent_dir.mkdir()
    script_path = agent_dir / "bootstrap_project.py"
    script_path.write_text("")

    detected_root = bootstrap_module.detect_repo_root(script_path)

    assert detected_root == tmp_path


def test_list_project_files_respects_ignore_and_reserved_dirs(bootstrap_module, tmp_path):
    (tmp_path / ".gitignore").write_text("ignored.txt\n", encoding="utf-8")
    keep_dir = tmp_path / "src"
    keep_dir.mkdir()
    keep_file = keep_dir / "keep.py"
    keep_file.write_text("print('hi')", encoding="utf-8")
    # Ignored files
    (tmp_path / "ignored.txt").write_text("skip me", encoding="utf-8")
    (tmp_path / "agent-system").mkdir()
    (tmp_path / "agent-information").mkdir()

    files = bootstrap_module.list_project_files(tmp_path)

    assert keep_file in files
    assert all("ignored.txt" not in str(f) for f in files)
    assert all("agent-system" not in f.parts for f in files)


def test_infer_languages_detects_known_extensions(bootstrap_module, tmp_path):
    paths = [
        tmp_path / "file.py",
        tmp_path / "component.tsx",
        tmp_path / "page.html",
        tmp_path / "style.css",
    ]
    for path in paths:
        path.write_text("content", encoding="utf-8")

    languages = bootstrap_module.infer_languages(paths)

    assert "Python" in languages
    assert "TypeScript" in languages
    assert "HTML" in languages
    assert "CSS" in languages


def test_build_context_index_and_prompts(bootstrap_module, tmp_path):
    project_file = tmp_path / "src.py"
    project_file.write_text("line1\nline2\nline3\n", encoding="utf-8")

    context_index = bootstrap_module.build_context_index([project_file], tmp_path)
    bootstrap_module.write_prompt_summaries(tmp_path, context_index)

    prompts_root = tmp_path / "agent-information" / "docs" / "source"
    dir_prompt = prompts_root / "README.prompt.md"
    file_prompt = prompts_root / "src.py.prompt.md"

    assert dir_prompt.exists()
    assert file_prompt.exists()
    assert "Directory Documentation Prompt" in dir_prompt.read_text(encoding="utf-8")
    assert "File Documentation Prompt" in file_prompt.read_text(encoding="utf-8")


def test_bootstrap_project_generates_artifacts(bootstrap_module, tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hello')", encoding="utf-8")

    bootstrap_module.bootstrap_project(tmp_path)

    profile = tmp_path / "agent-information" / "bootstrap" / "project_profile.json"
    context = tmp_path / "agent-information" / "bootstrap" / "context_index.json"
    report = tmp_path / "agent-information" / "docs" / "bootstrap-report.md"
    assert profile.exists()
    assert context.exists()
    assert report.exists()
