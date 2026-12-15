import com.android.tools.smali.baksmali.Baksmali;
import com.android.tools.smali.baksmali.BaksmaliOptions;
import com.android.tools.smali.dexlib2.Opcodes;
import com.android.tools.smali.dexlib2.dexbacked.DexBackedDexFile;

import java.io.File;
import java.nio.file.Files;

public class DexToSmali {
    public static void main(String[] args) throws Exception {
        byte[] data = Files.readAllBytes(new File(args[0]).toPath());
        Opcodes opcodes = new Opcodes(21, 0);
        DexBackedDexFile dex = new DexBackedDexFile(opcodes, data, 0);
        BaksmaliOptions opts = new BaksmaliOptions();
        opts.debugInfo = false;
        Baksmali.disassembleDexFile(dex, new File(args[1]), 1, opts);
    }
}
