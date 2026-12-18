import pytest

from orquesta_mesh.model import MeshConfigError, edge_from_dict


def test_edge_rejects_unknown_keys():
    with pytest.raises(MeshConfigError, match="unknown keys perhour"):
        edge_from_dict({"from": "builder", "to": "architect", "perhour": 20})


def test_edge_accepts_every_documented_key():
    e = edge_from_dict({"from": "builder", "to": "architect", "kind": "encargo", "capabilities": ["review"],
                        "approval": "target", "per_hour": 5, "share_diff": False})
    assert (e.kind, e.approval, e.per_hour, e.share_diff) == ("encargo", "target", 5, False)
