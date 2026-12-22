// The shader translator (dm/gfx/tools/dmsh_xlate/Program.cs, unchanged) as a native library: the same work as the program's command line, called in the process that needs it.
using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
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

    // What reading an NSP needs of .NET: SHA-256 and AES-128 (LibHac's, which on arm64 are .NET's, and on a Mac .NET's are the system's). The standards' own test values
    // (FIPS 180-2 "abc", FIPS 197 C.1); then 64 MB of AES. 0 or the number of the check that failed; *mbPerSecond is the AES speed
    [UnmanagedCallersOnly(EntryPoint = "nx_crypto_test")]
    public static unsafe int NxCryptoTest(double* mbPerSecond)
    {
        try
        {
            if (Convert.ToHexString(SHA256.HashData("abc"u8)) != "BA7816BF8F01CFEA414140DE5DAE2223B00361A396177A9CB410FF61F20015AD") return 1;
            using var sha = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            sha.AppendData("a"u8); sha.AppendData("bc"u8);
            if (Convert.ToHexString(sha.GetHashAndReset()) != "BA7816BF8F01CFEA414140DE5DAE2223B00361A396177A9CB410FF61F20015AD") return 2;
            using var aes = Aes.Create();
            aes.Key = Convert.FromHexString("000102030405060708090A0B0C0D0E0F");
            byte[] plain = Convert.FromHexString("00112233445566778899AABBCCDDEEFF");
            byte[] coded = aes.EncryptEcb(plain, PaddingMode.None);
            if (Convert.ToHexString(coded) != "69C4E0D86A7B0430D8CDB78070B4C55A") return 3;
            if (!aes.DecryptEcb(coded, PaddingMode.None).AsSpan().SequenceEqual(plain)) return 4;
            byte[] block = new byte[8 << 20];
            long t = Stopwatch.GetTimestamp();
            for (int i = 0; i < 8; i++) aes.EncryptEcb(block, block, PaddingMode.None);
            *mbPerSecond = 64 / Stopwatch.GetElapsedTime(t).TotalSeconds;
            return 0;
        }
        catch (Exception e) { Console.Error.WriteLine($"[RED] nx_crypto_test: {e}"); return 100; }
    }

    static void Fall(int depth)
    {
        if (depth <= 0) throw new InvalidOperationException("42");
        try { Fall(depth - 1); } finally { GC.KeepAlive(depth); }
    }
}
