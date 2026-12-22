"""Puts nxcs.c's disassembly in place of the one in Capstone's Python binding, for arm64. The binding stays whole for everything else, and in use when the module is missing or does not fit."""
import ctypes, sys


def install():   # → whether the fast one is in place
    try: import capstone
    except ImportError: return False   # the tool that needs it says so itself
    from capstone import arm64
    if getattr(capstone.Cs, 'nxcs', False): return True
    try: import nxcs
    except ImportError as e: return refuse(e)
    I, O = capstone._cs_insn, arm64.Arm64Op
    theirs = (ctypes.sizeof(I), I.op_str.offset, I.detail.offset, capstone._cs_detail.arch.offset, ctypes.sizeof(arm64.CsArm64), ctypes.sizeof(O), O.value.offset, O.access.offset)
    if nxcs.layout() != theirs: return refuse(f'the structures differ: {nxcs.layout()}, {theirs}')
    lib = capstone._cs
    nxcs.setup(*(ctypes.cast(f, ctypes.c_void_p).value for f in (lib.cs_disasm, lib.cs_free, lib.cs_errno, lib.cs_regs_access, lib.cs_reg_name)), capstone.CsError)
    Cs, fast = capstone.Cs, nxcs.disasm
    slow, slow_lite = Cs.disasm, Cs.disasm_lite

    def disasm(self, code, offset, count=0):
        if self.arch != capstone.CS_ARCH_ARM64 or self._skipdata: return slow(self, code, offset, count)
        return fast(self, self.csh.value, self._detail, False, code, offset, count)

    def disasm_lite(self, code, offset, count=0):
        if self.arch != capstone.CS_ARCH_ARM64 or self._skipdata: return slow_lite(self, code, offset, count)
        return fast(self, self.csh.value, False, True, code, offset, count)

    Cs.disasm, Cs.disasm_lite, Cs.nxcs, Cs.slow, Cs.with_register = disasm, disasm_lite, True, (slow, slow_lite), staticmethod(nxcs.with_register)
    return True


def refuse(why):
    print(f'[YELLOW] translate: Capstone\'s own binding is used, which is several times slower: {why}', file=sys.stderr, flush=True)
    return False
