import com.sun.source.tree.*;
import com.sun.source.util.*;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import javax.tools.*;

/** 只解析源码，不进行类型解析、注解处理或项目类加载。 */
class JavaAudit extends TreeScanner<Void, Void> {
    private final CompilationUnitTree unit;
    private final SourcePositions positions;
    private final PrintWriter report;
    private final int index;

    JavaAudit(CompilationUnitTree unit, SourcePositions positions, PrintWriter report, int index) {
        this.unit = unit;
        this.positions = positions;
        this.report = report;
        this.index = index;
    }

    private void issue(Tree node, String rule) {
        long line = unit.getLineMap().getLineNumber(positions.getStartPosition(unit, node));
        report.println(index + "\t" + line + "\t" + rule);
    }

    @Override
    public Void visitCatch(CatchTree node, Void unused) {
        if (node.getBlock().getStatements().isEmpty()) {
            issue(node, "JAVA-EMPTY-CATCH");
        }
        return super.visitCatch(node, unused);
    }

    @Override
    public Void visitIf(IfTree node, Void unused) {
        if (node.getThenStatement().getKind() == Tree.Kind.EMPTY_STATEMENT) {
            issue(node, "JAVA-EMPTY-IF");
        }
        return super.visitIf(node, unused);
    }

    public static void main(String[] args) throws Exception {
        var compiler = ToolProvider.getSystemJavaCompiler();
        var diagnostics = new DiagnosticCollector<JavaFileObject>();
        var paths = Files.readAllLines(Path.of(args[0])).stream().map(Path::of).toList();
        var indices = new HashMap<Path, Integer>();
        for (int i = 0; i < paths.size(); i++) {
            indices.put(paths.get(i), i);
        }
        try (var manager = compiler.getStandardFileManager(diagnostics, Locale.ROOT, StandardCharsets.UTF_8);
             var report = new PrintWriter(args[1], StandardCharsets.UTF_8)) {
            var task = (JavacTask) compiler.getTask(null, manager, diagnostics,
                    List.of("-proc:none", "-Xmaxerrs", "0", "--release", args[2]), null,
                    manager.getJavaFileObjectsFromPaths(paths));
            var positions = Trees.instance(task).getSourcePositions();
            for (var unit : task.parse()) {
                int index = indices.get(Path.of(unit.getSourceFile().toUri()));
                new JavaAudit(unit, positions, report, index).scan(unit, null);
                report.println(index + "\tOK");
            }
            for (var diagnostic : diagnostics.getDiagnostics()) {
                if (diagnostic.getKind() != Diagnostic.Kind.ERROR) continue;
                if (diagnostic.getSource() == null) {
                    throw new IllegalStateException(diagnostic.toString());
                }
                int index = indices.get(Path.of(diagnostic.getSource().toUri()));
                String message = diagnostic.getMessage(Locale.ROOT).replaceAll("\\s+", " ");
                report.println(index + "\t" + Math.max(1, diagnostic.getLineNumber())
                        + "\tJAVA-SYNTAX\t" + message);
            }
            if (report.checkError()) throw new java.io.IOException("Cannot write Java report");
        }
    }
}
