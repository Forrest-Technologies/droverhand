# Hears what the app announces, the way Narrator does. Load it, call Start-Listening once, then
# Wait-Announced. Windows offers these events only through the native automation interfaces, so
# the unused members of IUIAutomation5 are placeholders that keep the order of its methods.
$unused = (1..62 | ForEach-Object { "void Unused$_();" }) -join ' '
$types = @"
using System;
using System.Collections.Concurrent;
using System.Runtime.InteropServices;
using System.Threading;

namespace Drover {
    [ComImport, Guid("c7cb2637-e6c2-4d0c-85de-4948c02175c7"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface INotificationHandler {
        void Handle([MarshalAs(UnmanagedType.IUnknown)] object sender, int kind, int processing,
            [MarshalAs(UnmanagedType.BStr)] string text, [MarshalAs(UnmanagedType.BStr)] string activity);
    }

    [ComImport, Guid("25f700c8-d816-4057-a9dc-3cbdee77e256"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IAutomation5 {
        void CompareElements(); void CompareRuntimeIds();
        [return: MarshalAs(UnmanagedType.IUnknown)] object GetRootElement();
        UNUSED
        void AddNotificationEventHandler([MarshalAs(UnmanagedType.IUnknown)] object element, int scope,
            [MarshalAs(UnmanagedType.IUnknown)] object cache, INotificationHandler handler);
    }

    [ClassInterface(ClassInterfaceType.None)]
    public class Listener : INotificationHandler {
        public static readonly ConcurrentQueue<string> Heard = new ConcurrentQueue<string>();
        static readonly Listener shared = new Listener();
        static object automation;
        public void Handle(object sender, int kind, int processing, string text, string activity) { Heard.Enqueue(text ?? ""); }
        public static void Start() {
            Exception problem = null;
            var ready = new ManualResetEventSlim();
            var thread = new Thread(() => {
                try {
                    automation = Activator.CreateInstance(Type.GetTypeFromCLSID(new Guid("e22ad333-b25f-460c-83d0-0581107395c9")));
                    var five = (IAutomation5)automation;
                    // 7 is the element, its children and everything below them.
                    five.AddNotificationEventHandler(five.GetRootElement(), 7, null, shared);
                } catch (Exception error) { problem = error; }
                ready.Set();
                Thread.Sleep(Timeout.Infinite);
            });
            thread.IsBackground = true;
            thread.SetApartmentState(ApartmentState.MTA);
            thread.Start();
            ready.Wait();
            if (problem != null) throw new InvalidOperationException("Announcements could not be heard.", problem);
        }
    }
}
"@
Add-Type -TypeDefinition $types.Replace('UNUSED', $unused)

function Start-Listening { [Drover.Listener]::Start() }

function Wait-Announced([string]$Text) {
    Wait-For "the announcement '$Text'" { @([Drover.Listener]::Heard) -like $Text } 10 | Out-Null
}
