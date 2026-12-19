import bolts.AggregateException;
import bolts.CancellationTokenSource;
import bolts.Continuation;
import bolts.Task;
import bolts.TaskCompletionSource;
import java.util.Arrays;
import java.util.concurrent.Callable;
import java.util.concurrent.Executor;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;

/**
 * Exercises the Bolts Task surface Fresco 3.7.0 uses, plus cancellation and
 * fault paths. Run once against bolts-tasks 1.4.0 and once against the 1.5.0
 * scratch build.
 */
public final class TaskCompatTest {
    private static int failures;

    public static void main(String[] args) throws Exception {
        immediateResult();
        callOnExecutor();
        continueWithTaskAndToken();
        faultedTask();
        cancelledTask();
        completionSource();
        whenAllFault();
        rejectingExecutor();
        if (failures != 0) {
            throw new AssertionError(failures + " Task checks failed");
        }
        System.out.println("TASK_COMPAT_OK");
        System.exit(0);
    }

    private static void immediateResult() {
        Task<Boolean> task = Task.forResult(true);
        check("forResult completed", task.isCompleted());
        check("forResult value", Boolean.TRUE.equals(task.getResult()));
        check("forResult not faulted", !task.isFaulted());
        check("forResult not cancelled", !task.isCancelled());
    }

    private static void callOnExecutor() throws Exception {
        var executor = Executors.newSingleThreadExecutor();
        try {
            Task<String> task = Task.call(new Callable<String>() {
                public String call() {
                    return "disk";
                }
            }, executor);
            task.waitForCompletion();
            check("call result", "disk".equals(task.getResult()));
        } finally {
            executor.shutdownNow();
        }
    }

    private static void continueWithTaskAndToken() throws Exception {
        var cts = new CancellationTokenSource();
        Task<Boolean> first = Task.forResult(false);
        Task<Boolean> chained = first.continueWithTask(new Continuation<Boolean, Task<Boolean>>() {
            public Task<Boolean> then(Task<Boolean> task) {
                return Task.forResult(true);
            }
        }, cts.getToken());
        chained.waitForCompletion();
        check("continueWithTask", Boolean.TRUE.equals(chained.getResult()));

        Task<Void> continued = first.continueWith(new Continuation<Boolean, Void>() {
            public Void then(Task<Boolean> task) {
                return null;
            }
        });
        continued.waitForCompletion();
        check("continueWith completed", continued.isCompleted());
    }

    private static void faultedTask() throws Exception {
        var error = new IllegalStateException("cache-read-failed");
        Task<EncodedDummy> task = Task.forError(error);
        task.waitForCompletion();
        check("forError faulted", task.isFaulted());
        check("forError error", task.getError() == error);
        var seen = new AtomicBoolean(false);
        task.continueWith(new Continuation<EncodedDummy, Void>() {
            public Void then(Task<EncodedDummy> completed) {
                seen.set(completed.isFaulted() && completed.getError() == error);
                return null;
            }
        }).waitForCompletion();
        check("fault continuation", seen.get());
    }

    private static void cancelledTask() throws Exception {
        Task<Boolean> task = Task.cancelled();
        check("cancelled", task.isCancelled());
        var seen = new AtomicBoolean(false);
        task.continueWith(new Continuation<Boolean, Void>() {
            public Void then(Task<Boolean> completed) {
                seen.set(completed.isCancelled());
                return null;
            }
        }).waitForCompletion();
        check("cancelled continuation", seen.get());

        var cts = new CancellationTokenSource();
        cts.cancel();
        Task<Boolean> skipped = Task.forResult(true).continueWith(new Continuation<Boolean, Boolean>() {
            public Boolean then(Task<Boolean> completed) {
                return false;
            }
        }, cts.getToken());
        skipped.waitForCompletion();
        check("cancelled token skips continuation", skipped.isCancelled());
    }

    private static void completionSource() throws Exception {
        var source = new TaskCompletionSource<String>();
        Task<String> task = source.getTask();
        check("tcs pending", !task.isCompleted());
        source.setResult("ok");
        task.waitForCompletion();
        check("tcs result", "ok".equals(task.getResult()));
    }

    private static void whenAllFault() throws Exception {
        Task<Void> all = Task.whenAll(Arrays.asList(
            Task.forResult(null),
            Task.forError(new IllegalArgumentException("one")),
            Task.forError(new IllegalStateException("two"))
        ));
        all.waitForCompletion();
        check("whenAll faulted", all.isFaulted());
        check("whenAll aggregate", all.getError() instanceof AggregateException);
    }

    private static void rejectingExecutor() throws Exception {
        Executor rejecting = command -> {
            throw new java.util.concurrent.RejectedExecutionException("no-disk-thread");
        };
        Task<Boolean> task;
        try {
            task = Task.call(() -> true, rejecting);
        } catch (RuntimeException ex) {
            check("rejecting executor throws or faults", true);
            return;
        }
        task.waitForCompletion();
        check("rejecting executor faulted", task.isFaulted());
        check("rejecting executor error", task.getError() != null);
    }

    private static void check(String name, boolean condition) {
        if (!condition) {
            failures++;
            System.err.println("FAIL " + name);
        } else {
            System.out.println("PASS " + name);
        }
    }

    private static final class EncodedDummy {
    }
}
