namespace Drover.Companion;

/// <summary>
/// The accessibility service the person turns on in Android's settings. While it is on, the companion can read the
/// windows on the screen and act in them, and it runs the connector; turning it off ends both at once. It listens to
/// nothing the person types. It keeps one window a pixel in size that is told when a touch begins anywhere on the
/// screen, and nothing of where or what, so the person's touch can pause a bot.
/// </summary>
[Service(
    Name = "com.forresttechnologies.drover.companion.ScreenService",
    Label = "DroverHand Companion",
    Permission = Android.Manifest.Permission.BindAccessibilityService,
    Exported = true)]
[IntentFilter(["android.accessibilityservice.AccessibilityService"])]
[MetaData("android.accessibilityservice", Resource = "@xml/screen_service")]
public sealed class ScreenService : AccessibilityService
{
    #region Private Fields

    private View? touchWatch;

    #endregion

    #region Overrides

    /// <summary>The companion acts on what it is asked for and reads the screen then; it follows no events.</summary>
    public override void OnAccessibilityEvent(AccessibilityEvent? e)
    {
    }

    public override void OnInterrupt()
    {
    }

    protected override void OnServiceConnected()
    {
        base.OnServiceConnected();
        WatchForTouches();
        Companion.Of(this).ServiceStarted(this);
    }

    public override bool OnUnbind(Intent? intent)
    {
        Companion.Of(this).ServiceStopped();
        StopWatchingForTouches();
        return base.OnUnbind(intent);
    }

    #endregion

    #region Public Methods

    /// <summary>The package of the app in front, or null when Android gives none.</summary>
    public string? ForegroundApp()
    {
        using var root = RootInActiveWindow;
        return root?.PackageName;
    }

    #endregion

    #region The Person's Touch

    private void WatchForTouches()
    {
        if (touchWatch is not null || GetSystemService(WindowService).JavaCast<IWindowManager>() is not { } windows)
        {
            return;
        }

        var layout = new WindowManagerLayoutParams(
            1,
            1,
            WindowManagerTypes.AccessibilityOverlay,
            WindowManagerFlags.NotFocusable | WindowManagerFlags.NotTouchModal | WindowManagerFlags.WatchOutsideTouch,
            Android.Graphics.Format.Translucent)
        {
            Gravity = GravityFlags.Top | GravityFlags.Start,
        };
        touchWatch = new TouchBegan(this, Companion.Of(this).TouchBegan);
        windows.AddView(touchWatch, layout);
    }

    private void StopWatchingForTouches()
    {
        if (touchWatch is not null && GetSystemService(WindowService).JavaCast<IWindowManager>() is { } windows)
        {
            windows.RemoveView(touchWatch);
        }

        touchWatch = null;
    }

    #endregion

    #region Nested Types

    /// <summary>Reports only the input source and device type when contact begins.</summary>
    private sealed class TouchBegan(Context context, Action<PhoneTouch> began) : View(context)
    {
        #region Overrides

        public override bool OnTouchEvent(MotionEvent? e)
        {
            if (e?.ActionMasked is MotionEventActions.Outside or MotionEventActions.Down)
            {
                var fromScreen = e.IsFromSource(InputSourceType.Touchscreen)
                    || e.IsFromSource(InputSourceType.Stylus)
                    || e.IsFromSource(InputSourceType.BluetoothStylus);
                began(new PhoneTouch(e.DeviceId, e.Device?.IsVirtual, fromScreen));
            }

            return false;
        }

        #endregion
    }

    #endregion
}
