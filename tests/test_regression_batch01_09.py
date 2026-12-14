import unittest
from strata.core.types import ResourceSpec, TargetId, TargetSpec
from strata.dag.graph import BuildGraph
from strata.dag.query import GraphQueryEngine

def target(label, deps=()):
    tid = TargetId.parse(label)
    return TargetSpec(
        id=tid,
        rule_name="regression",
        srcs=(),
        outs=(tid.name + ".out",),
        deps=tuple(TargetId.parse(dep) for dep in deps),
        command=("python", "-c", "pass"),
        resources=ResourceSpec(cpu_slots=1),
    )

class TestDagDepthRegression(unittest.TestCase):
    def test_deps_depth_one_returns_only_direct_dependencies(self):
        graph = BuildGraph({
            "//:app": target("//:app", ("//:left", "//:right")),
            "//:left": target("//:left", ("//:base",)),
            "//:right": target("//:right", ("//:base",)),
            "//:base": target("//:base"),
        })
        query = GraphQueryEngine(graph)
        self.assertEqual(query.deps("//:app", depth=1), ["//:left", "//:right"])

if __name__ == "__main__":
    unittest.main()