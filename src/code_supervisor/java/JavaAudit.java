import com.sun.source.doctree.DocTree;
import com.sun.source.doctree.ParamTree;
import com.sun.source.doctree.ThrowsTree;
import com.sun.source.tree.*;
import javax.lang.model.element.Modifier;
import com.sun.source.util.*;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.*;
import java.util.*;
import javax.tools.*;

/** 只解析源码，不进行类型解析、注解处理或项目类加载。 */
class JavaAudit extends TreePathScanner<Void, Void> {
    private final CompilationUnitTree unit;
    private final SourcePositions positions;
    private final PrintWriter report;
    private final int index;
    private final DocTrees docs;

    JavaAudit(CompilationUnitTree unit, SourcePositions positions, PrintWriter report, int index, DocTrees docs) {
        this.unit = unit;
        this.positions = positions;
        this.report = report;
        this.index = index;
        this.docs = docs;
    }

    private void issue(Tree node, String rule) {
        long line = unit.getLineMap().getLineNumber(positions.getStartPosition(unit, node));
        report.println(index + "\t" + line + "\t" + rule);
    }

    private boolean chinese(List<? extends DocTree> text) {
        return text.stream().anyMatch(t -> t.getKind() == DocTree.Kind.TEXT
                && ((com.sun.source.doctree.TextTree) t).getBody().codePoints().anyMatch(c ->
                    Character.UnicodeScript.of(c) == Character.UnicodeScript.HAN));
    }

    @Override
    public Void visitMethod(MethodTree method, Void unused) {
        var flags = method.getModifiers().getFlags();
        var parent = getCurrentPath().getParentPath().getLeaf();
        boolean visible = flags.contains(Modifier.PUBLIC) || flags.contains(Modifier.PROTECTED)
                || (parent.getKind() == Tree.Kind.INTERFACE && !flags.contains(Modifier.PRIVATE));
        if (docs != null && visible) {
            var comment = docs.getDocCommentTree(getCurrentPath());
            if (comment == null || !chinese(comment.getFullBody())) {
                issue(method, "JAVA-DOC-SUMMARY");
            }
            var params = new HashSet<String>();
            var exceptions = new HashSet<String>();
            boolean returns = false;
            if (comment != null) {
                for (var tag : comment.getBlockTags()) {
                    if (tag instanceof ParamTree param && !param.isTypeParameter()
                            && chinese(param.getDescription())) {
                        params.add(param.getName().toString());
                    }
                    if (tag instanceof ThrowsTree thrown && chinese(thrown.getDescription())) {
                        exceptions.add(thrown.getExceptionName().getSignature());
                    }
                    if (tag instanceof com.sun.source.doctree.ReturnTree result
                            && chinese(result.getDescription())) returns = true;
                }
            }
            for (var param : method.getParameters()) {
                if (!params.contains(param.getName().toString())) {
                    issue(method, "JAVA-DOC-PARAM\t" + param.getName());
                }
            }
            if (method.getReturnType() != null && !method.getReturnType().toString().equals("void")
                    && !returns) issue(method, "JAVA-DOC-RETURN");
            for (var thrown : method.getThrows()) {
                String name = thrown.toString();
                if (!exceptions.contains(name) && !exceptions.contains(name.substring(name.lastIndexOf('.') + 1))) {
                    issue(method, "JAVA-DOC-THROWS\t" + name);
                }
            }
        }
        return super.visitMethod(method, unused);
    }

    @Override
    public Void visitMethodInvocation(MethodInvocationTree call, Void unused) {
        if (call.getMethodSelect() instanceof MemberSelectTree select
                && select.getIdentifier().contentEquals("isAssignableFrom")
                && select.getExpression() instanceof MethodInvocationTree component
                && component.getMethodSelect() instanceof MemberSelectTree getter
                && getter.getIdentifier().contentEquals("getComponentType")
                && component.getArguments().isEmpty()
                && call.getArguments().size() == 1
                && call.getArguments().get(0) instanceof MemberSelectTree literal
                && literal.getIdentifier().contentEquals("class")) {
            issue(call, "JAVA-ARRAY-ASSIGNABILITY");
        }
        return super.visitMethodInvocation(call, unused);
    }

    /** 跟踪同一类内无歧义的单返回值谓词，重载和递归不推断。 */
    private boolean typePredicate(ExpressionTree value, ClassTree owner, Set<MethodTree> seen) {
        while (value instanceof ParenthesizedTree group) value = group.getExpression();
        if (value instanceof InstanceOfTree) return true;
        if (!(value instanceof MethodInvocationTree call) || owner == null) return false;
        String name;
        if (call.getMethodSelect() instanceof IdentifierTree simple) {
            name = simple.getName().toString();
        } else if (call.getMethodSelect() instanceof MemberSelectTree select
                && select.getExpression() instanceof IdentifierTree receiver
                && receiver.getName().contentEquals("this")) {
            name = select.getIdentifier().toString();
        } else {
            return false;
        }
        MethodTree target = null;
        for (Tree member : owner.getMembers()) {
            if (member instanceof MethodTree method && method.getName().contentEquals(name)
                    && method.getParameters().size() == call.getArguments().size()) {
                if (target != null) return false;
                target = method;
            }
        }
        if (target == null || target.getBody() == null || !seen.add(target)) return false;
        var statements = target.getBody().getStatements();
        return statements.size() == 1 && statements.get(0) instanceof ReturnTree result
                && typePredicate(result.getExpression(), owner, seen);
    }

    @Override
    public Void visitEnhancedForLoop(EnhancedForLoopTree loop, Void unused) {
        StatementTree body = loop.getStatement();
        if (body instanceof BlockTree block) {
            var statements = block.getStatements();
            if (!statements.isEmpty() && statements.subList(0, statements.size() - 1)
                    .stream().allMatch(statement -> statement instanceof VariableTree)) {
                body = statements.get(statements.size() - 1);
            }
        }
        var scope = getCurrentPath();
        while (scope != null && !(scope.getLeaf() instanceof ClassTree)) scope = scope.getParentPath();
        if (body instanceof ReturnTree exit && typePredicate(exit.getExpression(),
                scope == null ? null : (ClassTree) scope.getLeaf(), new HashSet<>())) {
            issue(exit, "JAVA-FIRST-ELEMENT");
        }
        return super.visitEnhancedForLoop(loop, unused);
    }

    /** 仅沿顺序语句和 if 分支退出路径查找后继，不跨循环、返回或方法边界。 */
    private StatementTree successor(TreePath path) {
        while (path.getParentPath() != null) {
            Tree current = path.getLeaf();
            path = path.getParentPath();
            if (path.getLeaf() instanceof BlockTree block) {
                var statements = block.getStatements();
                int index = statements.indexOf(current);
                if (index < 0) return null;
                if (index + 1 < statements.size()) return statements.get(index + 1);
            } else if (!(path.getLeaf() instanceof IfTree)) {
                return null;
            }
        }
        return null;
    }

    private String invocation(StatementTree statement) {
        if (statement instanceof ExpressionStatementTree expr
                && expr.getExpression() instanceof MethodInvocationTree call) {
            return call.getMethodSelect().toString();
        }
        return "";
    }

    private boolean expectedFailure(TryTree attempt) {
        var body = attempt.getBlock().getStatements();
        if (body.size() < 2) return false;
        String call = invocation(body.get(body.size() - 1));
        if (!Set.of("fail", "Assert.fail", "Assertions.fail", "org.junit.Assert.fail",
                "org.junit.jupiter.api.Assertions.fail").contains(call)) return false;
        for (var path = getCurrentPath(); path != null; path = path.getParentPath()) {
            if (path.getLeaf() instanceof MethodTree method) {
                return method.getModifiers().getAnnotations().stream().anyMatch(annotation -> {
                    String type = annotation.getAnnotationType().toString();
                    return type.equals("Test") || type.endsWith(".Test") || type.endsWith("ParameterizedTest");
                });
            }
        }
        return false;
    }

    private String catchRule(CatchTree node) {
        TreePath parent = getCurrentPath().getParentPath();
        if (!(parent.getLeaf() instanceof TryTree attempt)) return "JAVA-EMPTY-CATCH";
        if (expectedFailure(attempt)) return "JAVA-CATCH-ASSERTION";
        if (attempt.getFinallyBlock() != null && !attempt.getFinallyBlock().getStatements().isEmpty())
            return "JAVA-EMPTY-CATCH";
        StatementTree next = successor(parent);
        if (next instanceof ThrowTree) return "JAVA-CATCH-TRANSLATION";
        if (next instanceof TryTree nested && !nested.getBlock().getStatements().isEmpty())
            next = nested.getBlock().getStatements().get(0);
        String action = invocation(next);
        if (action.matches("(?:.*[.])?(?:deny|reject|close|disconnect)"))
            return "JAVA-CATCH-REJECTION";
        var body = attempt.getBlock().getStatements();
        if (!body.isEmpty() && body.get(body.size() - 1) instanceof ReturnTree
                && next instanceof ReturnTree fallback && fallback.getExpression() instanceof LiteralTree)
            return "JAVA-CATCH-FALLBACK";
        return "JAVA-EMPTY-CATCH";
    }

    @Override
    public Void visitCatch(CatchTree node, Void unused) {
        if (node.getBlock().getStatements().isEmpty()) {
            issue(node, catchRule(node));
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
            var docs = Boolean.parseBoolean(args[3]) ? DocTrees.instance(task) : null;
            for (var unit : task.parse()) {
                int index = indices.get(Path.of(unit.getSourceFile().toUri()));
                new JavaAudit(unit, positions, report, index, docs).scan(unit, null);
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
