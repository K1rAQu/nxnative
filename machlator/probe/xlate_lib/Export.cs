// The shader translator (dm/gfx/tools/dmsh_xlate/Program.cs, unchanged) as a native library: the same work as the program's command line, called in the process that needs it.
using System;
using System.Runtime.InteropServices;
using System.Text;

static partial class SwshXlate
{
    // dmsh_xlate <jobs.json> <output folder>: the program's exit code, 100 for an exception it did not catch itself
    [UnmanagedCallersOnly(EntryPoint = "nx_xlate")]
    public static int NxXlate(IntPtr jobs, IntPtr output)
    {
        try { return Main(new[] { Marshal.PtrToStringUTF8(jobs), Marshal.PtrToStringUTF8(output) }); }
        catch (Exception e) { Console.Error.WriteLine($"[RED] nx_xlate: {e.GetType().Name}: {e.Message}"); return 100; }
    }

    // The digest of the translator's sources (dmsh_xlate --source-sha) into a buffer; its length
    [UnmanagedCallersOnly(EntryPoint = "nx_xlate_source_sha")]
    public static unsafe int NxSourceSha(byte* buffer, int size)
    {
        byte[] s = Encoding.UTF8.GetBytes(SourceSha);
        int n = Math.Min(s.Length, size - 1);
        if (n < 0) return 0;
        s.AsSpan(0, n).CopyTo(new Span<byte>(buffer, n));
        buffer[n] = 0;
        return n;
    }

    // An exception thrown, caught and answered inside the library: what the translator relies on for a shader it cannot read
    [UnmanagedCallersOnly(EntryPoint = "nx_xlate_exception_test")]
    public static int NxExceptionTest(int depth)
    {
        try { Fall(depth); return -1; }
        catch (InvalidOperationException e) { return int.Parse(e.Message); }
    }

    static void Fall(int depth)
    {
        if (depth <= 0) throw new InvalidOperationException("42");
        try { Fall(depth - 1); } finally { GC.KeepAlive(depth); }
    }
}
