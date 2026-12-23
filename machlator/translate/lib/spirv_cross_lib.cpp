// spirv-cross as a library: the conversion dmsh_build.py starts as a program (dmsh_chain.CROSS_MSL, --msl-pad-fragment-output), for a process that cannot start another one.
// The options are those main.cpp's compile_iteration sets for that command line.
#include "spirv_msl.hpp"
#include "spirv_parser.hpp"
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <map>
#include <string>
#include <utility>
#include <vector>

using namespace SPIRV_CROSS_NAMESPACE;

static char *copy(const std::string &s) {
    char *p = static_cast<char *>(malloc(s.size() + 1));
    if (p) memcpy(p, s.c_str(), s.size() + 1);
    return p;
}

// The Metal text of a SPIR-V module, or nullptr and the reason in *error; both are freed with nx_free
extern "C" __attribute__((visibility("default"))) char *nx_spirv_to_msl(const uint32_t *words, size_t count, int pad_fragment, char **error) {
    if (error) *error = nullptr;
    try {
        Parser parser(std::vector<uint32_t>(words, words + count));
        parser.parse();
        CompilerMSL msl(std::move(parser.get_parsed_ir()));
        CompilerMSL::Options m = msl.get_msl_options();
        m.msl_version = 30200;
        m.argument_buffers = true;
        m.texture_buffer_native = true;
        m.pad_fragment_output_components = pad_fragment != 0;
        m.ios_support_base_vertex_instance = true;
        msl.set_msl_options(m);
        CompilerGLSL::Options g = msl.get_common_options();
        g.vertex.fixup_clipspace = false;
        g.vertex.flip_vert_y = false;
        msl.set_common_options(g);
        return copy(msl.compile());
    } catch (const std::exception &e) {
        if (error) *error = copy(e.what());
    } catch (...) {
        if (error) *error = copy("unknown exception");
    }
    return nullptr;
}

// The GLSL text of a module (spirv-cross <file> --version 450), which dmsh_build.py's gs_slice reads for a geometry shader
extern "C" __attribute__((visibility("default"))) char *nx_spirv_to_glsl(const uint32_t *words, size_t count, int, char **error) {
    if (error) *error = nullptr;
    try {
        Parser parser(std::vector<uint32_t>(words, words + count));
        parser.parse();
        CompilerGLSL glsl(std::move(parser.get_parsed_ir()));
        CompilerGLSL::Options g = glsl.get_common_options();
        g.version = 450;
        g.es = false;
        glsl.set_common_options(g);
        return copy(glsl.compile());
    } catch (const std::exception &e) {
        if (error) *error = copy(e.what());
    } catch (...) {
        if (error) *error = copy("unknown exception");
    }
    return nullptr;
}

// dm/gfx/tools/dmsh_wrap.py's wrap_signed_integers, word for word the same result (machlator/translate/test_wrap.py): signed arithmetic on unsigned bit patterns.
// → 1 and the new module in *out (nx_free), 0 when nothing changes, -1 for a module the script refuses or one unlike what it reads
extern "C" __attribute__((visibility("default"))) int nx_wrap_signed(const uint32_t *w, size_t n, uint32_t **out, size_t *out_n) {
    enum { TypeInt = 21, TypeVector = 23, ConstantNull = 46, Function = 54, Bitcast = 124, Negate = 126, Add = 128, Subtract = 130, Multiply = 132, ShiftLeft = 196 };
    *out = nullptr; *out_n = 0;
    if (n < 5) return -1;
    try {
        std::map<uint32_t, uint32_t> sint, uint;                          // width → type
        std::map<std::pair<uint32_t, uint32_t>, uint32_t> vectors;        // (component type, count) → type
        for (size_t at = 5; at < n;) {
            size_t size = w[at] >> 16; uint32_t op = w[at] & 0xffff;
            if (!size || at + size > n) return -1;
            if (op == TypeInt) { if (size != 4) return -1; (w[at + 3] ? sint : uint)[w[at + 2]] = w[at + 1]; }
            if (op == TypeVector) { if (size != 4) return -1; vectors[{w[at + 2], w[at + 3]}] = w[at + 1]; }
            at += size;
        }
        std::map<uint32_t, std::pair<uint32_t, uint32_t>> types;          // signed type → (width, count)
        for (auto &s : sint) types[s.second] = {s.first, 1};
        for (auto &s : sint) for (auto &v : vectors) if (v.first.first == s.second) types[v.second] = {s.first, v.first.second};
        uint32_t bound = w[3];
        std::vector<uint32_t> add, code; code.reserve(n + n / 4);
        std::map<uint32_t, uint32_t> zeroes;
        auto put = [](std::vector<uint32_t> &to, uint32_t op, std::initializer_list<uint32_t> a) { to.push_back(uint32_t(a.size() + 1) << 16 | op); to.insert(to.end(), a); };
        auto unsigned_type = [&](uint32_t width, uint32_t count) {
            if (!uint.count(width)) { uint32_t id = bound++; uint[width] = id; put(add, TypeInt, {id, width, 0}); }
            uint32_t scalar = uint[width];
            if (count == 1) return scalar;
            auto k = std::make_pair(scalar, count);
            if (!vectors.count(k)) { uint32_t id = bound++; vectors[k] = id; put(add, TypeVector, {id, scalar, count}); }
            return vectors[k];
        };
        size_t first = SIZE_MAX;
        for (size_t at = 5; at < n;) {
            size_t size = w[at] >> 16; uint32_t op = w[at] & 0xffff; const uint32_t *a = w + at + 1;
            if (op == Function && first == SIZE_MAX) first = code.size();
            bool wraps = op == Add || op == Subtract || op == Multiply || op == ShiftLeft || op == Negate;
            if (wraps && size != (op == Negate ? 4u : 5u)) return -1;
            auto t = wraps ? types.find(a[0]) : types.end();
            if (t == types.end()) code.insert(code.end(), w + at, w + at + size);
            else {
                uint32_t bits = unsigned_type(t->second.first, t->second.second), left = bound++, value = bound++;
                put(code, Bitcast, {bits, left, a[2]});
                if (op == Negate) {
                    if (!zeroes.count(bits)) { uint32_t id = bound++; zeroes[bits] = id; put(add, ConstantNull, {bits, id}); }
                    put(code, Subtract, {bits, value, zeroes[bits], left});
                } else if (op == ShiftLeft) put(code, op, {bits, value, left, a[3]});
                else { uint32_t right = bound++; put(code, Bitcast, {bits, right, a[3]}); put(code, op, {bits, value, left, right}); }
                put(code, Bitcast, {a[0], a[1], value});
            }
            at += size;
        }
        if (bound == w[3]) return 0;
        if (first == SIZE_MAX) return -1;
        size_t total = 5 + add.size() + code.size();
        uint32_t *r = static_cast<uint32_t *>(malloc(total * 4));
        if (!r) return -1;
        memcpy(r, w, 20); r[3] = bound;
        memcpy(r + 5, code.data(), first * 4);
        if (!add.empty()) memcpy(r + 5 + first, add.data(), add.size() * 4);
        memcpy(r + 5 + first + add.size(), code.data() + first, (code.size() - first) * 4);
        *out = r; *out_n = total;
        return 1;
    } catch (...) { return -1; }
}

extern "C" __attribute__((visibility("default"))) void nx_free(void *p) { free(p); }
