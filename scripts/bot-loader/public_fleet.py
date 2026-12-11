"""Parse and generate public fleet pages from a models file."""

import os
import re
from typing import Dict, List, Tuple, Optional, Any

def parse_fleet_models_and_aliases(text: str) -> Tuple[Dict[str, List[str]], Dict[str, List[str]]]:
    """Parse machine models and aliases from fleet models text."""
    # Lazy import to allow fixes to entity_pages
    import entity_pages
    
    machines = {}
    aliases = {}
    models_section = False
    current_machine = None
    
    for line in text.splitlines():
        if line.startswith("## Models by host"):
            models_section = True
            continue
        elif models_section and line.startswith("## "):
            break
            
        if not models_section:
            continue
            
        machine_match = re.match(r"^###\s+(\S+)(?:\s+\((.*)\))?\s*$", line)
        if machine_match:
            name = machine_match.group(1).lower()
            current_machine = name
            machines[name] = []
            aliases[name] = []
            
            # Check for alias in parentheses
            parenthetical = machine_match.group(2)
            if (parenthetical and 
                re.match(r"^[A-Za-z0-9]+$", parenthetical) and 
                not parenthetical.startswith("Tailscale")):
                aliases[name].append(parenthetical)
            continue
            
        if current_machine is None:
            continue
            
        # Match bullet lines starting with "- `"
        if line.strip().startswith("- `"):
            # Use the correct regex to extract models text
            model_match = re.compile(r"`\)?:\s+(?P<models>[^`]+)$").search(line)
            if model_match:
                model_text = model_match.group("models")
                models = [m.strip() for m in model_text.split(",")]
                for model in models:
                    # Remove parentheticals
                    model = re.sub(r"\([^)]*\)", "", model).strip()
                    # Check if it's a valid model ID
                    if (re.match(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$", model) and 
                        ".ts.net" not in model):
                        if model not in machines[current_machine]:
                            machines[current_machine].append(model)
    
    return machines, aliases

def always_on(name: str, patterns: List[str]) -> bool:
    """Check if a machine name matches any always-on pattern."""
    for pattern in patterns:
        if pattern.endswith("*"):
            prefix = pattern[:-1]
            if name.startswith(prefix):
                return True
        elif name == pattern:
            return True
    return False

def build_fleet_pages(cfg: Dict[str, Any], roots: Dict[str, str]) -> Tuple[Dict[str, bytes], Dict]:
    """Build public fleet pages from configuration and source files."""
    # Lazy import to allow fixes to entity_pages
    import entity_pages
    
    report = {"written": {"fleet": 0}, "dropped": [], "fleet_source": "ok", "bytes": 0}
    pages = {}
    
    fleet_cfg = cfg["fleet"]
    
    if fleet_cfg.get("root") not in roots:
        report["fleet_source"] = "missing_root"
        text = ""
    else:
        root = roots[fleet_cfg["root"]]
        models_file_path = os.path.join(root, fleet_cfg["models_file"])
        
        try:
            with open(models_file_path, "r", encoding="utf-8") as f:
                text = f.read()
        except (FileNotFoundError, IOError):
            report["fleet_source"] = "missing"
            # Still generate the plan page
            text = ""
    
    machines, parsed_aliases = parse_fleet_models_and_aliases(text)
    
    # Merge with config aliases
    all_aliases = {}
    for name, machine_aliases in parsed_aliases.items():
        all_aliases[name] = sorted(list(set(machine_aliases + fleet_cfg.get("aliases", {}).get(name, []))))
    
    # Generate machine pages
    all_parsed_machines = set(machines.keys())
    for name, models in machines.items():
        slug = entity_pages.entity_slug(name)
        if slug is None:
            continue
            
        power_plan = "always-on" if always_on(name, fleet_cfg["always_on"]) else "on-demand"
        
        # Build body
        power_plan_body = "Power plan: always on." if power_plan == "always-on" else "Power plan: on demand, only for big chores."
        body_lines = [f"# {name}", "", power_plan_body]
        if models:
            body_lines.append("## Models")
            for model in models:
                body_lines.append(f"- {model}")
        else:
            body_lines.append("_No models listed in the source._")
        
        body = "\n".join(body_lines)
        
        # Build frontmatter
        frontmatter_lines = []
        frontmatter_lines.append("---")
        frontmatter_lines.append("type: " + entity_pages.yaml_str("machine"))
        frontmatter_lines.append("title: " + entity_pages.yaml_str(name))
        frontmatter_lines.append("visibility: " + entity_pages.yaml_str("world"))
        frontmatter_lines.append("group: " + entity_pages.yaml_str("fleet"))
        frontmatter_lines.append("power_plan: " + entity_pages.yaml_str(power_plan))
        if all_aliases.get(name):
            frontmatter_lines.append("aliases:")
            for alias in all_aliases[name]:
                frontmatter_lines.append(f"  - {entity_pages.yaml_str(alias)}")
        frontmatter_lines.append("models_source: " + entity_pages.yaml_str("fleet-models.md (box file)"))
        frontmatter_lines.append("---")
        
        page_text = "\n".join(frontmatter_lines) + "\n\n" + body
        
        # Apply privacy filter
        filtered_text, dropped_lines = entity_pages.privacy_filter(page_text)
        if dropped_lines > 0:
            report["dropped"].append({
                "path": f"public/fleet/machines/{slug}.md",
                "rule": "fail_closed_page"
            })
            continue
            
        pages[f"public/fleet/machines/{slug}.md"] = filtered_text.encode("utf-8")
        report["written"]["fleet"] += 1
        report["bytes"] += len(filtered_text.encode("utf-8"))
    
    # Generate plan page
    always_on_machines = []
    on_demand_machines = []
    
    for name in machines:
        if always_on(name, fleet_cfg["always_on"]):
            always_on_machines.append(name)
        else:
            on_demand_machines.append(name)
            
    # Add literal names that were not parsed
    for name in fleet_cfg["always_on"]:
        if not name.endswith("*") and name not in all_parsed_machines:
            always_on_machines.append(name)
    
    # Build plan body
    if report["fleet_source"] in ("missing_root", "missing"):
        plan_body = (
            "# Fleet low-power plan\n\n"
            "_The fleet source (models file) was not available when this page was built, "
            "so the plan is not listed here._"
        )
    else:
        plan_body_lines = ["# Fleet low-power plan", ""]
        plan_body_lines.append("## Always on")
        for machine in sorted(always_on_machines):
            if machine not in machines:
                plan_body_lines.append(f"- {machine} (not in the models file)")
            else:
                aliases_list = all_aliases.get(machine, [])
                if aliases_list:
                    plan_body_lines.append(f"- {machine} (alias: {', '.join(aliases_list)})")
                else:
                    plan_body_lines.append(f"- {machine}")

        plan_body_lines.append("")
        plan_body_lines.append("## On demand (big chores only)")
        if on_demand_machines:
            for machine in sorted(on_demand_machines):
                aliases_list = all_aliases.get(machine, [])
                if aliases_list:
                    plan_body_lines.append(f"- {machine} (alias: {', '.join(aliases_list)})")
                else:
                    plan_body_lines.append(f"- {machine}")
        else:
            plan_body_lines.append("_None._")

        plan_body = "\n".join(plan_body_lines)
    
    # Build frontmatter
    frontmatter_lines = []
    frontmatter_lines.append("---")
    frontmatter_lines.append("type: " + entity_pages.yaml_str("plan"))
    frontmatter_lines.append("title: " + entity_pages.yaml_str("Fleet low-power plan"))
    frontmatter_lines.append("visibility: " + entity_pages.yaml_str("world"))
    frontmatter_lines.append("group: " + entity_pages.yaml_str("fleet"))
    frontmatter_lines.append("plan_basis: " + entity_pages.yaml_str(fleet_cfg["plan_basis"]))
    frontmatter_lines.append("---")
    
    plan_text = "\n".join(frontmatter_lines) + "\n\n" + plan_body
    
    # Apply privacy filter
    filtered_plan_text, dropped_lines = entity_pages.privacy_filter(plan_text)
    if dropped_lines > 0:
        report["dropped"].append({
            "path": "public/fleet/low-power-plan.md",
            "rule": "fail_closed_page"
        })
    else:
        pages["public/fleet/low-power-plan.md"] = filtered_plan_text.encode("utf-8")
        report["bytes"] += len(filtered_plan_text.encode("utf-8"))
    
    return pages, report
