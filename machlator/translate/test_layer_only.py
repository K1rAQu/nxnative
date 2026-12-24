"""dmsh_geometry.layer_only: which geometry shaders are drawn as a layered pass. Shaders of our own, in the form SPIRV-Cross writes.

    python machlator/translate/test_layer_only.py
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'dm' / 'gfx' / 'tools'))
from dmsh_geometry import layer_only

HEAD = '''#version 450
layout(triangles) in;
layout(max_vertices = 3, triangle_strip) out;
layout(location = 0) in vec4 _10[3];
layout(location = 1) in vec4 _11[3];
layout(location = 0) out vec4 _20;
void main()
{
'''


def vertex(i, layer='floatBitsToInt(_11[%d].x)', index=None):
    k = i if index is None else index
    return ''.join(f'    float p{i}{c} = gl_in[{k}].gl_Position.{c};\n    gl_Position.{c} = p{i}{c};\n    _20.{c} = _10[{k}].{c};\n' for c in 'xyzw') + \
        f'    gl_Layer = {layer % k if "%" in layer else layer};\n    EmitVertex();\n'


def shader(*vertices, head=HEAD, tail='    EndPrimitive();\n'):
    return head + ''.join(vertices) + tail + '}\n'


class LayerOnly(unittest.TestCase):
    def yes(self, s): self.assertEqual(layer_only(s), ({'loc': 1, 'comp': 'x'}, ''))
    def no(self, s, why):
        fold, text = layer_only(s)
        self.assertIsNone(fold); self.assertIn(why, text)

    def test_plain(self): self.yes(shader(*map(vertex, range(3)))); self.yes(shader(*map(vertex, range(3)), tail=''))

    def test_through_locals(self):
        # the index in a local, the layer as an integer and back, a whole vector copied, a block that never runs
        v = ''.join(f'''    int i{i} = {i} * 1;
    int j{i} = i{i};
    vec4 a{i} = gl_in[j{i}].gl_Position;
    gl_Position = a{i};
    _20 = _10[j{i}];
    uint l{i} = floatBitsToUint(_11[j{i}].x);
    float f{i} = uintBitsToFloat(l{i});
    if (false)
    {{
        gl_Layer = 7;
    }}
    gl_Layer = int(floatBitsToUint(f{i}));
    EmitVertex();
''' for i in range(3))
        self.yes(shader(v))

    def test_layer_of_one_vertex(self): self.yes(shader(*(vertex(i, 'floatBitsToInt(_11[0].x)') for i in range(3))))

    def test_refused(self):
        three = [vertex(i) for i in range(3)]
        self.no(shader(*three, head=HEAD.replace('triangles) in', 'invocations = 6, triangles) in')), 'invocations = 6')
        self.no(shader(*three, vertex(0)), '4 vertices')
        self.no(shader(vertex(0), vertex(2), vertex(1)), 'vertex 1: position.x')                    # turned round: other facing
        self.no(shader(*three).replace('gl_Position.y = p1y', 'gl_Position.y = p1y * 2.0'), 'vertex 1: position.y')
        self.no(shader(*three).replace('_20.z = _10[2].z', '_20.z = _10[2].w'), 'vertex 2: output 0.z')
        self.no(shader(*(vertex(i, 'int(_11[%d].x)') for i in range(3))), 'layer')                   # a conversion, not the bits
        self.no(shader(*(vertex(i, '3') for i in range(3))), 'layer')
        self.no(shader(*(vertex(i, 'floatBitsToInt(_11[%d].x) + 1') for i in range(3))), 'layer')
        self.no(shader(three[0], three[1], vertex(2, 'floatBitsToInt(_11[%d].y)')), 'the layer comes from')
        self.no(shader('    if (_10[0].x > 0.0)\n    {\n', *three, tail='    }\n'), 'if (')
        self.no(shader('    imageStore(img, ivec2(0), vec4(1.0));\n', *three), 'imageStore')
        self.no(shader(three[0], three[1], '    EndPrimitive();\n', three[2]), 'ends early')
        self.no(shader(*three).replace('gl_Layer =', 'gl_ViewportIndex = 1;\n    gl_Layer =', 1), 'gl_ViewportIndex')


if __name__ == '__main__':
    unittest.main()
