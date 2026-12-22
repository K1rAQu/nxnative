// spirv-cross as a library: the conversion dmsh_build.py starts as a program (dmsh_chain.CROSS_MSL, --msl-pad-fragment-output), for a process that cannot start another one.
// The options are those main.cpp's compile_iteration sets for that command line.
#include "spirv_msl.hpp"
#include "spirv_parser.hpp"
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <exception>
#include <string>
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

extern "C" __attribute__((visibility("default"))) void nx_free(void *p) { free(p); }
