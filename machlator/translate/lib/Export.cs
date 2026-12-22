// The shader translator (dm/gfx/tools/dmsh_xlate/Program.cs, unchanged) as a native library: the same work as the program's command line, called in the process that needs it.
using System;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

static partial class SwshXlate
{
    static byte[] s_errors = Array.Empty<byte>();

    // dmsh_xlate <jobs.json> <output folder>: the program's exit code, 100 for an exception it did not catch itself. One call at a time (machlator/translate/nxshaders.py holds a lock)
    [UnmanagedCallersOnly(EntryPoint = "nx_xlate")]
    public static int NxXlate(IntPtr jobs, IntPtr output)
    {
        TextWriter was = Console.Error;
        var errors = new StringWriter();
        try
        {
            Console.SetError(errors);
            return Main(new[] { Marshal.PtrToStringUTF8(jobs), Marshal.PtrToStringUTF8(output) });
        }
        catch (Exception e) { errors.WriteLine($"[RED] nx_xlate: {e.GetType().Name}: {e.Message}"); return 100; }
        finally { Console.SetError(was); s_errors = Encoding.UTF8.GetBytes(errors.ToString()); }
    }

    // What the last call wrote to its error stream, cut to the buffer; its whole length
    [UnmanagedCallersOnly(EntryPoint = "nx_xlate_last_errors")]
    public static unsafe int NxLastErrors(byte* buffer, int size)
    {
        int n = Math.Min(s_errors.Length, size - 1);
        if (n < 0) return s_errors.Length;
        s_errors.AsSpan(0, n).CopyTo(new Span<byte>(buffer, n));
        buffer[n] = 0;
        return s_errors.Length;
    }
}
