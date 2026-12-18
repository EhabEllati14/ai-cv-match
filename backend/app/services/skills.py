"""Skill canonicalisation (spec 02 §3.5, VEC-06). Maps aliases to one canonical name; never adds skills."""

import re

from app.services.matching.normalize import normalize

_CANONICAL: dict[str, tuple[str, ...]] = {
    "Kubernetes": ("k8s", "kube", "eks", "aks", "gke", "كوبرنيتس", "קוברנטיס"),
    "JavaScript": ("js", "ecmascript", "جافاسكريبت"),
    "TypeScript": ("ts",),
    "PostgreSQL": ("postgres", "psql", "pgsql"),
    "Google Cloud": ("gcp", "google cloud platform"),
    "Amazon Web Services": ("aws", "amazon aws"),
    "Microsoft Azure": ("azure",),
    "Python": ("py", "python3", "بايثون", "פייתון"),
    "Machine Learning": ("ml",),
    "Large Language Models": ("llm", "llms"),
    "Retrieval-Augmented Generation": ("rag",),
    "Natural Language Processing": ("nlp",),
    "Continuous Integration / Delivery": ("ci/cd", "cicd", "ci", "cd"),
    "Infrastructure as Code": ("iac",),
    "React": ("react.js", "reactjs"),
    "Node.js": ("node", "nodejs"),
    "Next.js": ("nextjs", "next"),
    "C#": ("csharp", "c sharp"),
    "C++": ("cpp",),
    "Go": ("golang",),
    "Docker": ("containers", "docker compose", "docker-compose"),
    "Terraform": ("tf",),
    "GitHub Actions": ("gh actions",),
    "MongoDB": ("mongo",),
    "Elasticsearch": ("elastic", "es"),
    "FastAPI": ("fast api",),
    "scikit-learn": ("sklearn", "scikit learn"),
    "PyTorch": ("torch",),
    "TensorFlow": ("tf2",),
    "Amazon S3": ("s3",),
    "REST APIs": ("rest", "restful", "rest api"),
    "SQL": ("structured query language",),
}
_ALIAS_TO_CANONICAL = {normalize(a): c for c, aliases in _CANONICAL.items() for a in (*aliases, c)}
_SPLIT = re.compile(r"\s*[,/;|·•]\s*")


def canonical(term: str) -> str:
    """Canonical name for a known alias, otherwise the trimmed original term."""
    return _ALIAS_TO_CANONICAL.get(normalize(term), term.strip())


def is_known(term: str) -> bool:
    """True for a technology in the alias list (any spelling)."""
    return normalize(term) in _ALIAS_TO_CANONICAL


def canonical_set(terms: list[str]) -> set[str]:
    return {normalize(canonical(t)) for t in terms if t.strip()}


def aliases_of(canonical_name: str) -> set[str]:
    key = normalize(canonical(canonical_name))
    return {a for a, c in _ALIAS_TO_CANONICAL.items() if normalize(c) == key}


def seed_rows() -> list[tuple[str, str]]:
    return [(c, a) for c, aliases in _CANONICAL.items() for a in aliases]
