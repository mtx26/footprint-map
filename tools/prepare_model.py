"""prepare_model.py FROM.onnx TO.onnx: a D-FINE model made ready for `reread`. Run when the image `-reread` is built.

Its images are 640 by 640, one at a time; and each product of a matrix by a vector becomes one by a column, the only one
the graphics chip knows (onnxruntime-webgpu). The scores are the same."""
import os
import sys
import tempfile

import numpy
import onnx
import onnxruntime
from onnx import helper, numpy_helper


def prepare(source, target):
    m = onnx.load(source)
    for given in m.graph.input:
        for dim, n in zip(given.type.tensor_type.shape.dim, (1, 3, 640, 640)):
            dim.dim_value = n
    with tempfile.TemporaryDirectory() as d:  # worked out once: what does not depend on the image is then a plain table
        o = onnxruntime.SessionOptions()
        o.graph_optimization_level = onnxruntime.GraphOptimizationLevel.ORT_ENABLE_BASIC
        o.optimized_model_filepath = os.path.join(d, "simple.onnx")
        onnx.save(m, os.path.join(d, "fixed.onnx"))
        onnxruntime.InferenceSession(os.path.join(d, "fixed.onnx"), o, providers=["CPUExecutionProvider"])
        m = onnx.load(o.optimized_model_filepath)
    tables, nodes = {i.name: i for i in m.graph.initializer}, []
    for n in m.graph.node:
        nodes.append(n)
        if n.op_type == "MatMul" and n.input[1] in tables and len(tables[n.input[1]].dims) == 1:
            name, out = f"column{len(nodes)}", n.output[0]
            m.graph.initializer.extend([numpy_helper.from_array(numpy_helper.to_array(tables[n.input[1]]).reshape(-1, 1), name), numpy_helper.from_array(numpy.array([-1], numpy.int64), name + "_axis")])
            n.input[1], n.output[0] = name, name + "_out"
            nodes.append(helper.make_node("Squeeze", [name + "_out", name + "_axis"], [out], name=name + "_flat"))
    del m.graph.node[:]
    m.graph.node.extend(nodes)
    onnx.save(m, target)


if __name__ == "__main__":
    prepare(*sys.argv[1:])
