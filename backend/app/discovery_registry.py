"""Versioned MasterList category registry for multi-category discovery (Task 8A.1).

The registry is the single source of truth for how a MasterList category is
parsed, matched and reported. Behaviour is expressed as configuration -
reference sources, identity roles, accepted context columns, normalization and
matching strategy, identifier-protection rules and junk scopes - so the
discovery pipeline contains one dispatch point instead of scattered
per-category conditionals.

Changing any of this behaviour requires a version bump of
``CATEGORY_REGISTRY_VERSION`` so every stored discovery job records which
matching semantics produced its classifications.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from .masterlist_uploads import normalize_header

CATEGORY_REGISTRY_VERSION = "1"

# Matching strategies implemented by ``discovery_matching``.
CPU_MODEL_MATCHING = "cpu_model"
CLOUD_INSTANCE_MATCHING = "cloud_instance"
OEM_SERVER_MATCHING = "oem_server"
OS_VERSION_MATCHING = "os_version"


def registry_key(value: str | None) -> str:
    """Return the deterministic key form used for reference and alias lookup."""

    if not value:
        return ""
    return normalize_header(str(value))


@dataclass(frozen=True)
class ContextFieldSpec:
    """A discriminator that may accompany an exported value.

    ``aliases`` are accepted analyst-export column names. ``metadata_label`` is
    the label shared with reference metadata so ranking can compare an observed
    value against the reference row it came from.
    """

    role: str
    label: str
    aliases: tuple[str, ...]
    metadata_label: str = ""
    required: bool = False


@dataclass(frozen=True)
class ReferenceSourceSpec:
    """How to read one category's approved (but not necessarily verified) values."""

    label: str
    default_path: str
    sheet_names: tuple[str, ...]
    value_columns: tuple[str, ...]
    secondary_value_columns: tuple[tuple[str, ...], ...] = ()
    metadata_columns: tuple[tuple[str, tuple[str, ...]], ...] = ()
    distribution_columns: tuple[str, ...] = ()
    version_columns: tuple[str, ...] = ()
    alias_sheet_names: tuple[str, ...] = ()
    approval_status: str = "approval_not_verified"


@dataclass(frozen=True)
class CategorySpec:
    """Complete configuration for one MasterList category."""

    category: str
    supported: bool
    implemented: bool
    accepted_fields: tuple[str, ...]
    identity: str
    identity_roles: tuple[str, ...]
    context_key_roles: tuple[str, ...]
    required_context: tuple[str, ...]
    context: tuple[ContextFieldSpec, ...]
    normalization: str
    matching_strategy: str
    identifier_protection: str
    junk_scopes: tuple[str, ...]
    reference: ReferenceSourceSpec | None
    notes: str


_CPU_CONTEXT = (
    ContextFieldSpec(
        role="manufacturer",
        label="CPUManufacturer",
        aliases=(
            "cpu manufacturer",
            "cpumanufacturer",
            "manufacturer",
            "cpu vendor",
            "cpuvendor",
            "vendor",
        ),
        metadata_label="CPU manufacturer",
    ),
    ContextFieldSpec(
        role="model",
        label="Model",
        aliases=("model", "full model", "fullmodel", "cpu model name", "processorname"),
    ),
    ContextFieldSpec(
        role="family",
        label="Family",
        aliases=("family", "cpu family", "cpufamily", "processor family"),
        metadata_label="CPU family",
    ),
    ContextFieldSpec(
        role="cores",
        label="Core count",
        aliases=("core count", "corecount", "cores", "number of cores", "no.ofcores"),
        metadata_label="Core count",
    ),
)

_INSTANCE_CONTEXT = (
    ContextFieldSpec(
        role="provider",
        label="CloudProvider",
        aliases=(
            "cloud provider",
            "cloudprovider",
            "provider",
            "instance provider",
            "instanceprovider",
            "cloud",
        ),
        metadata_label="Instance provider",
        required=True,
    ),
    ContextFieldSpec(
        role="family",
        label="Instance family",
        aliases=("instance family", "instancefamily", "family"),
        metadata_label="Instance family",
    ),
    ContextFieldSpec(
        role="cpu_manufacturer",
        label="CPUManufacturer",
        aliases=("cpu manufacturer", "cpumanufacturer", "cpu vendor"),
        metadata_label="CPU manufacturer",
    ),
    ContextFieldSpec(
        role="cores",
        label="Core count",
        aliases=("core count", "corecount", "cores", "no.ofcores"),
        metadata_label="Core count",
    ),
)

_OEM_CONTEXT = (
    ContextFieldSpec(
        role="manufacturer",
        label="Manufacturer",
        aliases=(
            "manufacturer",
            "server manufacturer",
            "servermanufacturer",
            "oem",
            "vendor",
            "server oem",
            "serveroem",
        ),
        metadata_label="Manufacturer",
        required=True,
    ),
    ContextFieldSpec(
        role="model",
        label="Model",
        aliases=("model", "server model", "servermodel", "oem model", "oemmodel"),
        metadata_label="Model",
    ),
)

_OS_CONTEXT = (
    ContextFieldSpec(
        role="distribution",
        label="Distribution",
        aliases=(
            "distribution",
            "os distribution",
            "osdistribution",
            "distro",
            "operating system",
            "operatingsystem",
            "os family",
        ),
    ),
    ContextFieldSpec(
        role="version",
        label="Version",
        aliases=("version", "os version", "osversion", "release", "version number"),
        required=True,
    ),
)

_REGISTRY: dict[str, CategorySpec] = {
    "CPUModel": CategorySpec(
        category="CPUModel",
        supported=True,
        implemented=True,
        accepted_fields=("CPUModel", "ProcessorModel", "Model"),
        identity="CPUModel + CPUManufacturer when available",
        identity_roles=("manufacturer",),
        context_key_roles=("manufacturer", "model"),
        required_context=(),
        context=_CPU_CONTEXT,
        normalization="casefold + separator/whitespace collapse (deterministic)",
        matching_strategy=CPU_MODEL_MATCHING,
        identifier_protection="sku_token",
        junk_scopes=("CPUModel",),
        reference=ReferenceSourceSpec(
            label="CPUModel",
            default_path="sample_data/MasterList_v3_CPUModel.xlsx",
            sheet_names=("CPUModel", "CPU Model", "CPU"),
            value_columns=("cpumodel", "cpu model", "model name", "processor model"),
            secondary_value_columns=(("model", "full model", "processorname"),),
            metadata_columns=(
                ("CPU manufacturer", ("cpumanufacturer", "cpu manufacturer", "manufacturer")),
                ("CPU family", ("family", "cpufamily", "cpu family")),
                ("Core count", ("no.ofcores", "corecount", "core count", "cores")),
            ),
        ),
        notes=(
            "Model numbers, SKU suffixes and manufacturer identity are protected; "
            "a CPUModel context value must agree with the exported CPUModel."
        ),
    ),
    "instanceType": CategorySpec(
        category="instanceType",
        supported=True,
        implemented=True,
        accepted_fields=("instanceType", "InstanceType"),
        identity="CloudProvider + instanceType",
        identity_roles=("provider",),
        context_key_roles=("provider",),
        required_context=("provider",),
        context=_INSTANCE_CONTEXT,
        normalization="casefold + separator/whitespace collapse (deterministic)",
        matching_strategy=CLOUD_INSTANCE_MATCHING,
        identifier_protection="instance_chunk",
        junk_scopes=("instanceType",),
        reference=ReferenceSourceSpec(
            label="instanceType",
            default_path="sample_data/MasterList_v3_instanceType.xlsx",
            sheet_names=("instanceType", "InstanceType", "CloudInstance"),
            value_columns=("instancetype", "instance type", "name"),
            metadata_columns=(
                ("Instance provider", ("cloudprovider", "cloud provider", "provider")),
                ("Instance family", ("family", "instancefamily", "instance family")),
                ("CPU manufacturer", ("cpumanufacturer", "cpu manufacturer")),
                ("Core count", ("no.ofcores", "corecount", "core count", "cores")),
            ),
            alias_sheet_names=("Alias_instanceType", "Alias"),
        ),
        notes=(
            "Instance family, generation, size and provider are preserved; "
            "instances are never merged across cloud providers."
        ),
    ),
    "ServerOEM": CategorySpec(
        category="ServerOEM",
        supported=True,
        implemented=True,
        accepted_fields=("ServerOEM", "ServerModel", "Model"),
        identity="Manufacturer + Model",
        identity_roles=("manufacturer",),
        context_key_roles=("manufacturer",),
        required_context=("manufacturer",),
        context=_OEM_CONTEXT,
        normalization="casefold + separator/whitespace collapse (deterministic)",
        matching_strategy=OEM_SERVER_MATCHING,
        identifier_protection="model_token",
        junk_scopes=("ServerOEM",),
        reference=ReferenceSourceSpec(
            label="ServerOEM",
            default_path="sample_data/MasterList_v3_OEM_server.xlsx",
            sheet_names=("ServerOEM", "OEM", "Server"),
            value_columns=("model", "servermodel", "server model"),
            metadata_columns=(("Manufacturer", ("manufacturer", "servermanufacturer", "oem")),),
            alias_sheet_names=("Alias_ServerOEM", "Alias"),
        ),
        notes=(
            "Manufacturer and model are preserved; legal entity names are not "
            "assumed equivalent and identical model names are never merged "
            "across manufacturers."
        ),
    ),
    "OS": CategorySpec(
        category="OS",
        supported=True,
        implemented=True,
        accepted_fields=("OS", "OperatingSystem"),
        identity="OS distribution + exact version",
        identity_roles=("distribution", "version"),
        context_key_roles=("distribution", "version"),
        required_context=("version",),
        context=_OS_CONTEXT,
        normalization=(
            "distribution alias normalization + version token kept exact "
            "(trailing zeros are significant: 8.10 != 8.1)"
        ),
        matching_strategy=OS_VERSION_MATCHING,
        identifier_protection="exact_version",
        junk_scopes=("OS",),
        reference=ReferenceSourceSpec(
            label="OS",
            default_path="sample_data/OS_data.xlsx",
            sheet_names=("OS", "OS_data", "OperatingSystem"),
            value_columns=("os", "operating system", "os version", "osversion", "name"),
            distribution_columns=(
                "distribution",
                "os",
                "os distribution",
                "osdistribution",
                "operating system",
                "operatingsystem",
            ),
            version_columns=("version", "os version", "osversion", "release"),
        ),
        notes=(
            "Versions are compared token-exactly and distributions are never "
            "cross-matched. OS entries do not require source URLs in Task 8A.1."
        ),
    ),
    "GPU": CategorySpec(
        category="GPU",
        supported=True,
        implemented=False,
        accepted_fields=("GPUModel", "GPU"),
        identity="not defined",
        identity_roles=(),
        context_key_roles=(),
        required_context=(),
        context=(),
        normalization="not implemented",
        matching_strategy="",
        identifier_protection="none",
        junk_scopes=("GPU",),
        reference=None,
        notes=(
            "GPU remains unsupported until a reliable approved reference "
            "dataset exists; exports are stored and reported as UNRESOLVED."
        ),
    ),
}

CATEGORY_ALIASES: dict[str, str] = {
    "cpumodel": "CPUModel",
    "cpu": "CPUModel",
    "processormodel": "CPUModel",
    "processor": "CPUModel",
    "processors": "CPUModel",
    "instancetype": "instanceType",
    "cloudinstance": "instanceType",
    "instance": "instanceType",
    "serveroem": "ServerOEM",
    "server": "ServerOEM",
    "oem": "ServerOEM",
    "servermodel": "ServerOEM",
    "gpu": "GPU",
    "gpumodel": "GPU",
    "os": "OS",
    "operatingsystem": "OS",
}

# Distribution vocabulary. Keys are looked up in ``registry_key`` form; values
# are the deterministic distribution label used in canonical OS values.
_OS_DISTRIBUTION_VOCABULARY: tuple[tuple[str, tuple[str, ...]], ...] = (
    (
        "RHEL",
        (
            "rhel",
            "red hat",
            "redhat",
            "red hat enterprise",
            "red hat enterprise linux",
            "red hat enterprise linux server",
        ),
    ),
    ("Ubuntu", ("ubuntu", "ubuntu server", "ubuntu linux", "canonical ubuntu")),
    (
        "SLES",
        ("sles", "suse", "suse linux enterprise", "suse linux enterprise server"),
    ),
    ("openSUSE", ("opensuse", "open suse")),
    (
        "Windows Server",
        ("windows", "windows server", "microsoft windows", "microsoft windows server"),
    ),
    ("CentOS", ("centos", "centos linux", "centos stream")),
    ("Rocky Linux", ("rocky", "rocky linux", "rockylinux")),
    ("AlmaLinux", ("alma", "almalinux", "alma linux")),
    ("Debian", ("debian", "debian linux", "debian gnu linux")),
    ("Oracle Linux", ("oracle linux", "oraclelinux", "ol")),
    ("Amazon Linux", ("amazon linux", "amzn")),
    ("Fedora", ("fedora", "fedora linux")),
)

_OS_DISTRIBUTION_LOOKUP: dict[str, str] = {
    registry_key(alias): label
    for label, aliases in _OS_DISTRIBUTION_VOCABULARY
    for alias in aliases
}

_OS_DISTRIBUTION_NOISE = frozenset(
    {
        "lts",
        "linux",
        "server",
        "ga",
        "amd64",
        "x86_64",
        "x8664",
        "64bit",
        "64-bit",
    }
)

_OS_VERSION_TOKEN = re.compile(r"(?<![\w.])(v)?(\d+(?:\.\d+)*)(?![\w.])", re.IGNORECASE)
_OS_PARENTHETICAL = re.compile(r"\([^)]*\)")


def canonical_category(value: Any) -> str | None:
    """Return the registry category for a user-supplied category name."""

    if not isinstance(value, str):
        return None
    return CATEGORY_ALIASES.get(normalize_header(value))


def category_spec(category: str | None) -> CategorySpec | None:
    if not category:
        return None
    return _REGISTRY.get(category)


def implemented_categories() -> tuple[str, ...]:
    return tuple(
        spec.category for spec in _REGISTRY.values() if spec.implemented
    )


def supported_categories() -> tuple[str, ...]:
    return tuple(_REGISTRY)


def reference_specs() -> dict[str, ReferenceSourceSpec]:
    return {
        spec.category: spec.reference
        for spec in _REGISTRY.values()
        if spec.reference is not None
    }


def context_used(spec: CategorySpec, raw_context: dict[str, str]) -> list[dict[str, str]]:
    """Return the context that was actually supplied, in registry order."""

    normalized: dict[str, tuple[str, str]] = {}
    for key, value in raw_context.items():
        text = str(value).strip()
        if text:
            normalized.setdefault(normalize_header(str(key)), (str(key), text))
    used: list[dict[str, str]] = []
    for field in spec.context:
        for alias in field.aliases:
            key = normalize_header(alias)
            if key in normalized:
                column, value = normalized[key]
                used.append({"field": column, "value": value})
                break
    return used


def resolve_context(spec: CategorySpec, raw_context: dict[str, str]) -> dict[str, str]:
    """Map analyst-export columns onto registry context roles."""

    normalized = {
        normalize_header(str(key)): str(value).strip()
        for key, value in raw_context.items()
        if str(value).strip()
    }
    resolved: dict[str, str] = {}
    for field in spec.context:
        for alias in field.aliases:
            key = normalize_header(alias)
            if key in normalized:
                resolved[field.role] = normalized[key]
                break
    return resolved


def _strip_distribution_noise(text: str) -> str:
    words = text.split()
    while words and words[-1].casefold() in _OS_DISTRIBUTION_NOISE:
        words.pop()
    while words and words[0].casefold() in _OS_DISTRIBUTION_NOISE:
        words.pop(0)
    return " ".join(words)


def parse_os_value(value: str | None) -> tuple[str, str | None]:
    """Split an OS value into its distribution text and exact version token."""

    text = " ".join(str(value or "").split())
    if not text:
        return "", None
    match = _OS_VERSION_TOKEN.search(text)
    if match is None:
        return _OS_PARENTHETICAL.sub(" ", text).strip(), None
    version = match.group(2)
    distribution = _OS_PARENTHETICAL.sub(
        " ",
        (text[: match.start()] + " " + text[match.end() :]).strip(),
    )
    return " ".join(distribution.split()), version


def normalize_os_version(version: str | None) -> str:
    """Normalize an OS version without changing its numeric significance."""

    if version is None:
        return ""
    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(version)).strip())
    if text[:1] in {"v", "V"}:
        text = text[1:]
    return text.casefold()


def os_distribution_label(text: str | None) -> str:
    """Return the canonical distribution label, falling back to the input text."""

    cleaned = _strip_distribution_noise(" ".join(str(text or "").split()))
    label = _OS_DISTRIBUTION_LOOKUP.get(registry_key(cleaned))
    return label if label else cleaned


def os_distribution_key(text: str | None) -> str:
    """Return the identity key for an OS distribution (vocabulary-aware)."""

    return registry_key(os_distribution_label(text))


def os_distribution_is_known(text: str | None) -> bool:
    cleaned = _strip_distribution_noise(" ".join(str(text or "").split()))
    return registry_key(cleaned) in _OS_DISTRIBUTION_LOOKUP


def os_distribution_vocabulary() -> dict[str, str]:
    return dict(_OS_DISTRIBUTION_LOOKUP)


def registry_document() -> dict[str, Any]:
    """Return a JSON-serializable description of the active registry."""

    return {
        "version": CATEGORY_REGISTRY_VERSION,
        "categories": [
            {
                "category": spec.category,
                "supported": spec.supported,
                "implemented": spec.implemented,
                "accepted_fields": list(spec.accepted_fields),
                "identity": spec.identity,
                "identity_roles": list(spec.identity_roles),
                "required_context": list(spec.required_context),
                "normalization": spec.normalization,
                "matching_strategy": spec.matching_strategy or None,
                "identifier_protection": spec.identifier_protection,
                "junk_scopes": list(spec.junk_scopes),
                "reference": (
                    None
                    if spec.reference is None
                    else {
                        "label": spec.reference.label,
                        "default_path": spec.reference.default_path,
                        "sheet_names": list(spec.reference.sheet_names),
                        "approval_status": spec.reference.approval_status,
                    }
                ),
                "notes": spec.notes,
            }
            for spec in _REGISTRY.values()
        ],
    }
