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

class TestDagAllPathsRegression(unittest.TestCase):
    def test_max_paths_limits_returned_paths(self):
        graph = BuildGraph({
            "//:root": target("//:root", ("//:left", "//:right")),
            "//:left": target("//:left", ("//:end",)),
            "//:right": target("//:right", ("//:end",)),
            "//:end": target("//:end"),
        })
        query = GraphQueryEngine(graph)
        paths = query.allpaths("//:root", "//:end", max_paths=1)
        self.assertEqual(len(paths), 1)
        self.assertEqual(paths[0][0], "//:root")
        self.assertEqual(paths[0][-1], "//:end")

if __name__ == "__main__":
    unittest.main()