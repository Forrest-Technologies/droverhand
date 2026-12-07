namespace Drover.Engine.Bots;

/// <summary>The nine poses of a pose sheet, in the order its cells are read: left to right, top to bottom.</summary>
internal enum LookPose
{
    Neutral,
    Blink,
    Talk,
    Think,
    Focus,
    Happy,
    Sad,
    Curious,
    Tap,
}

/// <summary>
/// One character cut out in each pose, every frame the same size with the character in the same place. A look made
/// from a single picture holds that one picture for every pose.
/// </summary>
internal sealed class LookPoses(IReadOnlyList<SKBitmap> frames, bool cutOut, bool bust, int replaced) : IDisposable
{
    #region Properties

    /// <summary>False when the one picture kept its background, so it can only move inside its own square.</summary>
    public bool CutOut => cutOut;

    /// <summary>True when the character runs off the bottom of its frame, as a head and shoulders does.</summary>
    public bool Bust => bust;

    /// <summary>How many poses were unusable and show the neutral pose instead.</summary>
    public int Replaced => replaced;

    public int Edge => frames[0].Width;

    #endregion

    #region Public Methods

    public SKBitmap For(LookPose pose)
    {
        if (frames.Count == 1)
        {
            return frames[0];
        }

        // A tap that could not be used shows the thinking pose, so the hand stays up instead of vanishing.
        var tapLost = pose is LookPose.Tap && ReferenceEquals(frames[(int)pose], frames[(int)LookPose.Neutral]);
        return frames[(int)(tapLost ? LookPose.Think : pose)];
    }

    public void Dispose()
    {
        foreach (var frame in frames.Distinct())
        {
            frame.Dispose();
        }
    }

    #endregion
}

/// <summary>The poses read from a sheet, or the sentence saying why the sheet cannot be used.</summary>
internal sealed record PoseSheetResult(LookPoses? Poses, string? Refusal = null);

/// <summary>
/// Reads the one picture a model drew of a character in nine poses. Because the poses come from one picture, the
/// model drew one character, and this only has to find it: the background is keyed out, the grid is cut where the
/// space between the poses really is, stray marks are dropped, and every pose is set at one scale on one spot so the
/// character does not jump between frames, then moved the little it takes to lie over the neutral pose, because the
/// player fades from one pose to the next and a pose that sits a few pixels off shows as a double edge. A pose that
/// came out empty, or unlike the neutral one, shows the neutral pose instead. A sheet with too few usable poses is refused, and the caller asks again or falls back.
/// </summary>
internal static class PoseSheet
{
    #region Private Fields

    private static readonly SKSamplingOptions sampling = new(SKCubicResampler.Mitchell);

    #endregion

    #region Constants

    public const int Columns = 3;

    public const int Rows = 3;

    private const int MaxDimension = 8192;

    private const int MinimumUsablePoses = 6;

    private const int MaxMeanColourDistance = 48;

    // What a point costs where one pose has the character and the other does not: as much as two unlike colours.
    private const int MissingCost = 255;

    #endregion

    #region Public Methods

    public static PoseSheetResult Read(ReadOnlyMemory<byte> source, int edge, KeyColour key)
    {
        using var sheet = Decode(source);
        if (sheet is null)
        {
            return new PoseSheetResult(null, "The model's picture could not be read.");
        }

        if (!BackgroundKey.Remove(sheet, key.Colour))
        {
            return new PoseSheetResult(null, "The model did not draw a flat background behind the poses.");
        }

        var pixels = sheet.Pixels;
        var width = sheet.Width;
        var height = sheet.Height;
        var filled = Array.ConvertAll(pixels, colour => colour.Alpha >= 128);
        var columns = Cuts(Profile(filled, width, height, alongX: true), Columns);
        var rows = Cuts(Profile(filled, width, height, alongX: false), Rows);

        List<Cell> cells = [];
        for (var row = 0; row < Rows; row++)
        {
            for (var column = 0; column < Columns; column++)
            {
                cells.Add(ReadCell(
                    pixels,
                    filled,
                    width,
                    new SKRectI(columns[column], rows[row], columns[column + 1], rows[row + 1])));
            }
        }

        var neutral = cells[0];
        if (!neutral.Usable)
        {
            return new PoseSheetResult(null, "The model did not draw the nine poses apart.");
        }

        var kept = cells.Select(cell => cell.Usable && SameCharacter(cell, neutral) ? cell : neutral).ToList();
        var usable = kept.Count(cell => !ReferenceEquals(cell, neutral)) + 1;
        if (usable < MinimumUsablePoses)
        {
            return new PoseSheetResult(null, "The model did not keep one character across the nine poses.");
        }

        var largest = kept.Max(cell => Math.Max(cell.Bounds.Width, cell.Bounds.Height));
        var scale = edge * 0.96f / largest;
        Dictionary<Cell, SKBitmap> drawn = [];
        foreach (var cell in kept.Distinct())
        {
            drawn[cell] = Draw(pixels, width, cell, scale, edge);
        }

        var bust = neutral.Bounds.Bottom >= neutral.Area.Bottom - Math.Max(2, neutral.Area.Height / 50);
        foreach (var cell in kept.Distinct().Where(cell => !ReferenceEquals(cell, neutral)))
        {
            Settle(drawn[cell], drawn[neutral], bust);
        }

        return new PoseSheetResult(new LookPoses([.. kept.Select(cell => drawn[cell])], true, bust, cells.Count - usable));
    }

    /// <summary>
    /// One picture standing in for every pose, for a look that only moves the picture. Its background is taken out
    /// when it is flat; otherwise the picture keeps it and moves inside its own square.
    /// </summary>
    public static LookPoses? FromPicture(ReadOnlyMemory<byte> source, int edge)
    {
        using var picture = Decode(source);
        if (picture is null)
        {
            return null;
        }

        var cutOut = BackgroundKey.Remove(picture, null) && picture.Pixels.Any(colour => colour.Alpha < 128);
        var frame = new SKBitmap(new SKImageInfo(edge, edge, SKColorType.Bgra8888, SKAlphaType.Premul));
        using var canvas = new SKCanvas(frame);
        canvas.Clear(SKColors.Transparent);
        using var image = SKImage.FromBitmap(picture);
        canvas.DrawImage(image, new SKRect(0, 0, edge, edge), sampling);
        canvas.Flush();
        var bust = cutOut && Enumerable.Range(0, edge).Any(x => frame.GetPixel(x, edge - 1).Alpha >= 128);
        return new LookPoses([frame], cutOut, bust, 0);
    }

    /// <summary>A picture as premultiplied BGRA, the one format the rest of the look pipeline reads and writes.</summary>
    public static SKBitmap? Decode(
        ReadOnlyMemory<byte> source, int maxDecodeEdge = MaxDimension, int maxOutputEdge = MaxDimension)
    {
        using var data = SKData.CreateCopy(source.Span);
        using var codec = SKCodec.Create(data);
        if (codec is null
            || codec.Info.Width <= 0
            || codec.Info.Height <= 0
            || codec.Info.Width > maxDecodeEdge
            || codec.Info.Height > maxDecodeEdge
            || codec.FrameCount > 1)
        {
            return null;
        }

        using var decoded = SKBitmap.Decode(codec);
        if (decoded is null)
        {
            return null;
        }

        var scale = Math.Min(1d, maxOutputEdge / (double)Math.Max(decoded.Width, decoded.Height));
        var width = Math.Max(1, (int)Math.Round(decoded.Width * scale));
        var height = Math.Max(1, (int)Math.Round(decoded.Height * scale));
        var bitmap = new SKBitmap(new SKImageInfo(width, height, SKColorType.Bgra8888, SKAlphaType.Premul));
        using var canvas = new SKCanvas(bitmap);
        canvas.Clear(SKColors.Transparent);
        using var image = SKImage.FromBitmap(decoded);
        canvas.DrawImage(image, SKRect.Create(width, height), sampling);
        canvas.Flush();
        return bitmap;
    }

    #endregion

    #region Grid

    private static int[] Profile(bool[] filled, int width, int height, bool alongX)
    {
        var profile = new int[alongX ? width : height];
        for (var y = 0; y < height; y++)
        {
            for (var x = 0; x < width; x++)
            {
                if (filled[(y * width) + x])
                {
                    profile[alongX ? x : y]++;
                }
            }
        }

        return profile;
    }

    // A model does not draw an exact grid. Each cut is put on the emptiest line within a tenth of the picture of
    // where an exact grid would have it, and on the nearest such line when several are equally empty.
    private static int[] Cuts(int[] profile, int parts)
    {
        var length = profile.Length;
        var cuts = new int[parts + 1];
        cuts[parts] = length;
        var window = Math.Max(1, length / 10);
        for (var part = 1; part < parts; part++)
        {
            var exact = part * length / parts;
            var best = exact;
            for (var at = Math.Max(1, exact - window); at <= Math.Min(length - 1, exact + window); at++)
            {
                if (profile[at] < profile[best]
                    || (profile[at] == profile[best] && Math.Abs(at - exact) < Math.Abs(best - exact)))
                {
                    best = at;
                }
            }

            cuts[part] = best;
        }

        return cuts;
    }

    #endregion

    #region Cells

    private static Cell ReadCell(SKColor[] pixels, bool[] filled, int width, SKRectI area)
    {
        var labels = new int[area.Width * area.Height];
        List<int> sizes = [0];
        Queue<int> open = new();

        for (var start = 0; start < labels.Length; start++)
        {
            if (labels[start] != 0 || !Filled(start))
            {
                continue;
            }

            var label = sizes.Count;
            sizes.Add(0);
            labels[start] = label;
            open.Enqueue(start);
            while (open.TryDequeue(out var at))
            {
                sizes[label]++;
                var x = at % area.Width;
                var y = at / area.Width;
                Join(x > 0, at - 1);
                Join(x < area.Width - 1, at + 1);
                Join(y > 0, at - area.Width);
                Join(y < area.Height - 1, at + area.Width);
            }

            void Join(bool inside, int next)
            {
                if (inside && labels[next] == 0 && Filled(next))
                {
                    labels[next] = label;
                    open.Enqueue(next);
                }
            }
        }

        // A label, a grid line or a speck is far smaller than the character, and is left out.
        var floor = sizes.Max() / 20.0;
        var kept = Array.ConvertAll(labels, label => label != 0 && sizes[label] >= floor && sizes[label] > 0);
        return Measure(pixels, width, area, kept);

        bool Filled(int local) => filled[((area.Top + (local / area.Width)) * width) + area.Left + (local % area.Width)];
    }

    private static Cell Measure(SKColor[] pixels, int width, SKRectI area, bool[] kept)
    {
        var (left, top, right, bottom) = (int.MaxValue, int.MaxValue, int.MinValue, int.MinValue);
        long red = 0;
        long green = 0;
        long blue = 0;
        var size = 0;
        for (var local = 0; local < kept.Length; local++)
        {
            if (!kept[local])
            {
                continue;
            }

            var x = area.Left + (local % area.Width);
            var y = area.Top + (local / area.Width);
            var colour = pixels[(y * width) + x];
            (left, top, right, bottom) = (Math.Min(left, x), Math.Min(top, y), Math.Max(right, x + 1), Math.Max(bottom, y + 1));
            red += colour.Red;
            green += colour.Green;
            blue += colour.Blue;
            size++;
        }

        if (size == 0)
        {
            return new Cell(area, kept, SKRectI.Empty, 0, SKColors.Transparent, 0);
        }

        var bounds = new SKRectI(left, top, right, bottom);
        var mean = new SKColor((byte)(red / size), (byte)(green / size), (byte)(blue / size));
        return new Cell(area, kept, bounds, size, mean, Footing(area, kept, bounds));
    }

    // Where the character stands: the middle of its lowest third. Shoulders and feet stay put while a head tilts,
    // so lining the poses up here keeps the character still between frames.
    private static float Footing(SKRectI area, bool[] kept, SKRectI bounds)
    {
        long sum = 0;
        var count = 0;
        for (var y = bounds.Bottom - Math.Max(1, bounds.Height * 3 / 10); y < bounds.Bottom; y++)
        {
            for (var x = bounds.Left; x < bounds.Right; x++)
            {
                if (kept[((y - area.Top) * area.Width) + x - area.Left])
                {
                    sum += x;
                    count++;
                }
            }
        }

        return count == 0 ? bounds.MidX : (sum / (float)count) + 0.5f;
    }

    private static bool SameCharacter(Cell cell, Cell neutral)
    {
        var ratio = cell.Size / (double)neutral.Size;
        return ratio is >= 0.45 and <= 2.2
            && BackgroundKey.Distance(cell.Mean, neutral.Mean) <= MaxMeanColourDistance;
    }

    private static SKBitmap Draw(SKColor[] pixels, int width, Cell cell, float scale, int edge)
    {
        var bounds = cell.Bounds;
        var cut = new SKColor[bounds.Width * bounds.Height];
        for (var y = bounds.Top; y < bounds.Bottom; y++)
        {
            for (var x = bounds.Left; x < bounds.Right; x++)
            {
                if (cell.Kept[((y - cell.Area.Top) * cell.Area.Width) + x - cell.Area.Left])
                {
                    cut[((y - bounds.Top) * bounds.Width) + x - bounds.Left] = pixels[(y * width) + x];
                }
            }
        }

        using var character = new SKBitmap(new SKImageInfo(bounds.Width, bounds.Height, SKColorType.Bgra8888, SKAlphaType.Premul))
        {
            Pixels = cut,
        };
        var frame = new SKBitmap(new SKImageInfo(edge, edge, SKColorType.Bgra8888, SKAlphaType.Premul));
        using var canvas = new SKCanvas(frame);
        canvas.Clear(SKColors.Transparent);
        var left = (edge / 2f) - ((cell.Footing - bounds.Left) * scale);
        var top = edge - (bounds.Height * scale);
        using var image = SKImage.FromBitmap(character);
        canvas.DrawImage(image, new SKRect(left, top, left + (bounds.Width * scale), edge), sampling);
        canvas.Flush();
        return frame;
    }

    #endregion

    #region Settling

    // Moves a pose by whole pixels, a tenth of the frame across at most and less up or down, to where it differs
    // least from the neutral pose. A hand raised to the chin or a tilted head changes where a pose's footing is
    // found, and this puts the shoulders and the face back over the neutral ones. A pose that already lies best
    // where it is stays there. A head and shoulders moved up is carried on down to the frame's edge, where it was
    // cut, so no gap opens under it.
    private static void Settle(SKBitmap pose, SKBitmap neutral, bool bust)
    {
        var edge = neutral.Width;
        var across = Math.Max(1, edge / 10);
        var upOrDown = Math.Max(1, edge / 24);
        var step = Math.Max(1, edge / 96);
        var (still, moved) = (neutral.Pixels, pose.Pixels);
        var (best, bestX, bestY) = (Difference(still, moved, edge, 0, 0, step), 0, 0);
        for (var y = -upOrDown; y <= upOrDown; y++)
        {
            for (var x = -across; x <= across; x++)
            {
                var difference = Difference(still, moved, edge, x, y, step);
                if (difference < best)
                {
                    (best, bestX, bestY) = (difference, x, y);
                }
            }
        }

        if (bestX == 0 && bestY == 0)
        {
            return;
        }

        var placed = new SKColor[moved.Length];
        for (var y = Math.Max(0, bestY); y < edge; y++)
        {
            var from = y - bestY;
            if (from >= edge && !bust)
            {
                break;
            }

            for (var x = Math.Max(0, bestX); x < Math.Min(edge, edge + bestX); x++)
            {
                placed[(y * edge) + x] = moved[(Math.Min(from, edge - 1) * edge) + x - bestX];
            }
        }

        pose.Pixels = placed;
    }

    // How unlike the neutral pose a pose is when moved by x and y: where one is there and the other is not, and how
    // far apart their colours are where both are.
    private static long Difference(SKColor[] still, SKColor[] moved, int edge, int shiftX, int shiftY, int step)
    {
        long sum = 0;
        for (var y = 0; y < edge; y += step)
        {
            for (var x = 0; x < edge; x += step)
            {
                var (fromX, fromY) = (x - shiftX, y - shiftY);
                var one = still[(y * edge) + x];
                var other = fromX < 0 || fromY < 0 || fromX >= edge || fromY >= edge
                    ? SKColors.Transparent
                    : moved[(fromY * edge) + fromX];
                var (here, there) = (one.Alpha >= 128, other.Alpha >= 128);
                sum += here != there ? MissingCost : here ? BackgroundKey.Distance(one, other) : 0;
            }
        }

        return sum;
    }

    #endregion

    #region Nested Types

    private sealed record Cell(SKRectI Area, bool[] Kept, SKRectI Bounds, int Size, SKColor Mean, float Footing)
    {
        public bool Usable
        {
            get
            {
                var share = Size / (double)(Area.Width * Area.Height);
                return share is >= 0.05 and <= 0.95;
            }
        }
    }

    #endregion
}
