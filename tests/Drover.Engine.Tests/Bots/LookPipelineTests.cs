namespace Drover.Engine.Tests.Bots;

/// <summary>
/// The pictures here are drawn by the test, the way a model draws a pose sheet: nine figures of one character on a
/// key colour, never exactly on the grid, with an uneven fill.
/// </summary>
public sealed class LookPipelineTests
{
    #region Private Fields

    private const int Edge = 128;

    private static readonly SKColor magenta = new(255, 0, 255);

    private static readonly KeyColour sheetKey = KeyColour.For("A person in a jacket.");

    private static readonly SKColor skin = new(224, 172, 140);

    private static readonly SKColor jacket = new(40, 60, 110);

    #endregion

    #region Background

    [Fact]
    public void A_flat_background_is_removed_and_the_character_is_kept()
    {
        using var picture = Canvas(200, 200, canvas =>
        {
            canvas.Clear(new SKColor(250, 6, 247));
            Fill(canvas, new SKRect(60, 40, 140, 200), jacket);
        });
        Speckle(picture, 14);

        BackgroundKey.Remove(picture, magenta).Should().BeTrue();

        picture.GetPixel(2, 2).Alpha.Should().Be(0, "the uneven key colour is still one background");
        picture.GetPixel(100, 120).Should().Be(jacket.WithAlpha(255), "the character keeps its pixels and its colour");
    }

    [Theory]
    [InlineData(1536, 768, 1024, 512)]
    [InlineData(768, 1536, 512, 1024)]
    [InlineData(2049, 768, 0, 0)]
    public void Generated_cutouts_bound_decode_and_processing_dimensions(
        int width, int height, int outputWidth, int outputHeight)
    {
        using var picture = Canvas(width, height, canvas =>
        {
            canvas.Clear(magenta);
            Fill(canvas, new SKRect(width / 4, height / 4, width * 3 / 4, height * 3 / 4), jacket);
        });
        using var image = SKImage.FromBitmap(picture);
        using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);

        var bytes = encoded.ToArray();
        var cutout = LookPictures.CutOut(bytes, KeyColour.For("A cheerful robot."));

        if (outputWidth == 0)
        {
            cutout.Bytes.Should().BeNull();
            cutout.Check.Removed.Should().BeFalse();
            LookPictures.Clean(bytes, int.MaxValue).Bytes.Should().BeNull("fallback cannot bypass the decode cap");
            return;
        }

        cutout.Check.Removed.Should().BeTrue();
        using var cleaned = SKBitmap.Decode(cutout.Bytes!);
        (cleaned.Width, cleaned.Height).Should().Be((outputWidth, outputHeight));
        cleaned.GetPixel(0, 0).Alpha.Should().Be(0);
        cleaned.GetPixel(outputWidth / 2, outputHeight / 2).Should().Be(jacket);
    }

    [Fact]
    public void A_near_black_figure_with_the_backdrop_hue_is_preserved()
    {
        var nearBlack = new SKColor(8, 3, 8);
        using var picture = Canvas(120, 120, canvas =>
        {
            canvas.Clear(magenta);
            Fill(canvas, new SKRect(35, 25, 85, 120), nearBlack);
        });

        var cutout = BackgroundKey.RemoveGenerated(picture, magenta);

        cutout.Removed.Should().BeTrue();
        picture.GetPixel(0, 0).Alpha.Should().Be(0);
        picture.GetPixel(35, 60).Should().Be(nearBlack);
        picture.GetPixel(60, 119).Should().Be(nearBlack);
    }

    [Fact]
    public void A_generated_gradient_backdrop_is_removed()
    {
        using var picture = Backdrop(180, 180, (x, _) =>
        {
            var share = x / 179f;
            return new SKColor(
                (byte)(75 + (175 * share)),
                (byte)(8 + (42 * share)),
                (byte)(85 + (165 * share)));
        }, canvas => Fill(canvas, new SKRect(65, 35, 125, 180), jacket));

        var removal = BackgroundKey.RemoveGenerated(picture, magenta);

        removal.Removed.Should().BeTrue();
        removal.BorderMedian.Should().NotBeNull();
        removal.BorderShare.Should().BeGreaterThan(0.9);
        picture.GetPixel(4, 90).Alpha.Should().Be(0);
        picture.GetPixel(90, 90).Should().Be(jacket.WithAlpha(255));
    }

    [Fact]
    public void A_generated_vignette_backdrop_is_removed()
    {
        using var picture = Backdrop(180, 180, (x, y) =>
        {
            var distance = Math.Sqrt(Math.Pow(x - 89.5, 2) + Math.Pow(y - 89.5, 2)) / 126.6;
            var value = (byte)(235 - (125 * Math.Min(distance, 1)));
            return new SKColor(value, (byte)(value / 12), value);
        }, canvas => Fill(canvas, new SKRect(65, 35, 125, 180), jacket));

        var removal = BackgroundKey.RemoveGenerated(picture, magenta);

        removal.Removed.Should().BeTrue();
        picture.GetPixel(0, 0).Alpha.Should().Be(0);
        picture.GetPixel(90, 20).Alpha.Should().Be(0);
        picture.GetPixel(90, 90).Should().Be(jacket.WithAlpha(255));
    }

    [Fact]
    public void A_generated_soft_shadow_and_key_spill_are_removed()
    {
        using var picture = Backdrop(180, 180, (_, _) => new SKColor(238, 18, 232), canvas =>
        {
            for (var layer = 0; layer < 6; layer++)
            {
                using var shadow = new SKPaint
                {
                    Color = new SKColor(55, 8, 52, (byte)(30 + (layer * 22))),
                    IsAntialias = true,
                };
                canvas.DrawOval(
                    new SKRect(42 + (layer * 5), 138 + (layer * 2), 138 - (layer * 5), 172 - (layer * 2)),
                    shadow);
            }

            using var figure = new SKPaint { Color = jacket, IsAntialias = true };
            canvas.DrawCircle(90, 92, 48, figure);
        });

        var removal = BackgroundKey.RemoveGenerated(picture, magenta);

        removal.Removed.Should().BeTrue();
        picture.GetPixel(90, 158).Alpha.Should().Be(0, "the shadow is part of the generated backdrop");
        picture.GetPixel(48, 155).Alpha.Should().Be(0, "the faint outer shadow is removed with its darker centre");
        picture.GetPixel(90, 92).Should().Be(jacket.WithAlpha(255));
        var softened = picture.Pixels.Where(colour => colour.Alpha is > 0 and < 255).ToList();
        softened.Should().NotBeEmpty("the antialiased figure edge stays soft");
        softened.Should().OnlyContain(colour => colour.Blue > colour.Red, "the key colour is removed from edge pixels");
    }

    [Fact]
    public void A_generated_white_figure_keeps_its_soft_edge_and_clears_an_enclosed_backdrop()
    {
        var backdrop = new SKColor(238, 18, 232);
        var halfWhite = new SKColor(247, 137, 244);
        using var picture = Backdrop(180, 180, (_, _) => backdrop, canvas =>
        {
            Fill(canvas, new SKRect(39, 35, 40, 145), halfWhite);
            Fill(canvas, new SKRect(40, 35, 140, 145), SKColors.White);
            Fill(canvas, new SKRect(82, 82, 98, 98), backdrop);
        });

        var removal = BackgroundKey.RemoveGenerated(picture, magenta);

        removal.Removed.Should().BeTrue();
        picture.GetPixel(90, 90).Alpha.Should().Be(0, "a clean backdrop pocket enclosed by the figure is removed");
        var edge = picture.GetPixel(39, 90);
        edge.Alpha.Should().BeInRange(126, 130, "the white edge survives at about half opacity");
        edge.Red.Should().BeGreaterThanOrEqualTo(250);
        edge.Green.Should().BeGreaterThanOrEqualTo(250);
        edge.Blue.Should().BeGreaterThanOrEqualTo(250);
    }

    [Fact]
    public void A_generated_backdrop_shifted_from_the_requested_hue_is_removed()
    {
        var shifted = new SKColor(105, 18, 225);
        using var picture = Backdrop(
            160,
            160,
            (x, _) => new SKColor((byte)(95 + (x / 8)), shifted.Green, shifted.Blue),
            canvas => Fill(canvas, new SKRect(55, 30, 105, 160), jacket));

        BackgroundKey.Distance(shifted, magenta).Should().BeGreaterThan(130, "the former key check rejects it");

        var removal = BackgroundKey.RemoveGenerated(picture, magenta);

        removal.Removed.Should().BeTrue();
        picture.GetPixel(3, 80).Alpha.Should().Be(0);
        picture.GetPixel(80, 80).Should().Be(jacket.WithAlpha(255));
    }

    [Fact]
    public void A_generated_figure_may_touch_enough_of_the_border_to_break_the_flat_colour_check()
    {
        using var picture = Backdrop(
            180,
            180,
            (_, _) => new SKColor(245, 12, 240),
            canvas => Fill(canvas, new SKRect(0, 0, 72, 180), jacket));

        var removal = BackgroundKey.RemoveGenerated(picture, magenta);

        removal.Removed.Should().BeTrue();
        removal.BorderShare.Should().BeInRange(0.5, 0.6);
        picture.GetPixel(0, 90).Should().Be(jacket.WithAlpha(255));
        picture.GetPixel(150, 90).Alpha.Should().Be(0);
    }

    [Fact]
    public void A_generated_picture_with_no_backdrop_is_rejected_without_changing_it()
    {
        using var picture = Backdrop(180, 180, (x, y) =>
        {
            var hue = ((x * 7) + (y * 11)) % 360;
            return SKColor.FromHsv(hue, 80, 80);
        });
        var before = picture.Pixels;

        var removal = BackgroundKey.RemoveGenerated(picture, magenta);

        removal.Removed.Should().BeFalse();
        removal.FailedCheck.Should().NotBeNull();
        removal.BorderMedian.Should().NotBeNull();
        removal.BorderShare.Should().NotBeNull();
        picture.Pixels.Should().Equal(before, "a failed cutout returns the original generated picture");
    }

    [Fact]
    public void A_generated_picture_with_no_foreground_is_rejected_without_becoming_empty()
    {
        using var picture = Backdrop(120, 120, (x, _) =>
        {
            var value = (byte)(130 + x);
            return new SKColor(value, 12, value);
        });
        var before = picture.Pixels;

        var removal = BackgroundKey.RemoveGenerated(picture, magenta);

        removal.Removed.Should().BeFalse();
        removal.FailedCheck.Should().Be("foreground share");
        picture.Pixels.Should().Equal(
            before,
            "a model answer without a figure remains visible as the fallback picture");
    }

    [Fact]
    public void A_picture_with_scenery_keeps_its_background()
    {
        using var picture = Canvas(64, 64, canvas =>
        {
            Fill(canvas, new SKRect(0, 0, 32, 64), SKColors.DarkGreen);
            Fill(canvas, new SKRect(32, 0, 64, 64), SKColors.SaddleBrown);
        });

        BackgroundKey.Remove(picture, null).Should().BeFalse();

        picture.GetPixel(0, 0).Alpha.Should().Be(255, "a picture that is not on one flat colour is left as it was");
    }

    [Fact]
    public void A_light_part_of_the_character_is_not_taken_with_a_white_background()
    {
        using var picture = Canvas(100, 100, canvas =>
        {
            canvas.Clear(SKColors.White);
            Fill(canvas, new SKRect(20, 20, 80, 100), jacket);
            Fill(canvas, new SKRect(40, 40, 60, 60), SKColors.White);
        });

        BackgroundKey.Remove(picture, null).Should().BeTrue();

        picture.GetPixel(1, 1).Alpha.Should().Be(0);
        picture.GetPixel(50, 50).Alpha.Should().Be(255, "white the character encloses is the character's, not the background's");
    }

    [Fact]
    public void The_key_colour_is_chosen_to_be_unlike_the_character()
    {
        using var pink = Canvas(32, 32, canvas => canvas.Clear(new SKColor(240, 40, 220)));

        KeyColour.For(pink).Name.Should().NotBe("magenta");
        KeyColour.For("A cheerful robot.").Name.Should().Be("magenta");
        KeyColour.For("A pink flamingo.").Name.Should().Be("green");
    }

    #endregion

    #region Pose Sheet

    [Fact]
    public void A_pose_sheet_becomes_nine_cut_out_poses_of_one_character_in_one_place()
    {
        var read = PoseSheet.Read(Sheet(), Edge, sheetKey);

        read.Refusal.Should().BeNull();
        using var poses = read.Poses!;
        poses.Replaced.Should().Be(0);
        poses.CutOut.Should().BeTrue();
        poses.Bust.Should().BeTrue("the figures run off the bottom of their cells, like a head and shoulders");

        var standing = Enum.GetValues<LookPose>().Select(pose => Footing(poses.For(pose))).ToList();
        foreach (var pose in Enum.GetValues<LookPose>())
        {
            var frame = poses.For(pose);
            frame.Width.Should().Be(Edge);
            frame.GetPixel(0, 0).Alpha.Should().Be(0, "the key colour is gone from {0}", pose);
            frame.GetPixel(Edge / 2, Edge - 4).Alpha.Should().Be(255, "the character stands at the bottom centre in {0}", pose);
        }

        (standing.Max() - standing.Min()).Should().BeLessThan(
            2.5,
            "figures a model drew off the grid are set on one spot, so the character does not jump between frames");
    }

    [Fact]
    public void A_sheet_with_scenery_behind_the_poses_is_refused()
    {
        var read = PoseSheet.Read(Sheet(background: canvas =>
        {
            Fill(canvas, new SKRect(0, 0, 512, 1024), SKColors.DarkSlateGray);
            Fill(canvas, new SKRect(512, 0, 1024, 1024), SKColors.DarkOrange);
        }), Edge, sheetKey);

        read.Poses.Should().BeNull();
        read.Refusal.Should().Contain("flat background");
    }

    [Fact]
    public void A_pose_that_is_another_character_or_missing_shows_the_neutral_pose()
    {
        var read = PoseSheet.Read(Sheet(cell => cell switch
        {
            4 => new Figure(new SKColor(20, 150, 40), SKColors.Yellow),
            7 => null,
            _ => new Figure(skin, jacket),
        }), Edge, sheetKey);

        using var poses = read.Poses!;
        poses.Replaced.Should().Be(2);
        poses.For(LookPose.Focus).Should().BeSameAs(poses.For(LookPose.Neutral));
        poses.For(LookPose.Curious).Should().BeSameAs(poses.For(LookPose.Neutral));
        poses.For(LookPose.Talk).Should().NotBeSameAs(poses.For(LookPose.Neutral));
    }

    [Fact]
    public void A_sheet_that_did_not_keep_one_character_is_refused()
    {
        var read = PoseSheet.Read(
            Sheet(cell => cell < 3 ? new Figure(skin, jacket) : new Figure(new SKColor(20, 150, 40), SKColors.Yellow)),
            Edge,
            sheetKey);

        read.Poses.Should().BeNull();
        read.Refusal.Should().Contain("one character");
    }

    [Fact]
    public void Labels_and_grid_lines_a_model_added_are_left_out_of_the_poses()
    {
        var read = PoseSheet.Read(Sheet(decorate: canvas =>
        {
            Fill(canvas, new SKRect(339, 0, 342, 1024), SKColors.Black);
            Fill(canvas, new SKRect(20, 20, 60, 34), SKColors.Black);
        }), Edge, sheetKey);

        using var poses = read.Poses!;
        poses.Replaced.Should().Be(0);
        var neutral = poses.For(LookPose.Neutral);
        Enumerable.Range(0, Edge).Should().OnlyContain(
            y => neutral.GetPixel(0, y).Alpha == 0 && neutral.GetPixel(Edge - 1, y).Alpha == 0,
            "a label or a line is not part of the character");
    }

    #endregion

    #region Animation

    [Fact]
    public void The_sheet_holds_each_pose_once_and_every_state_is_keys_over_them()
    {
        using var poses = PoseSheet.Read(Sheet(), Edge, sheetKey).Poses!;

        var animation = LookAnimator.Compose(poses, 12, 8 * 1024 * 1024)!;

        var check = SpriteSheetRules.Validate(animation.Description, animation.Width, animation.Height, 12, Edge);
        check.Refusal.Should().BeNull();
        animation.Description.States.Keys.Should().BeEquivalentTo(BotLookStates.All);
        animation.Description.States[BotLookStates.Rest].Should().ContainSingle("nothing moves when nothing is happening");
        foreach (var state in BotLookStates.All.Where(state => state != BotLookStates.Rest))
        {
            Places(animation.Description.States[state]).Should().BeGreaterThan(1, "{0} must move", state);
        }

        var drawn = animation.Description.States.Values.SelectMany(keys => keys).Select(key => key.Frame).Distinct().Count();
        drawn.Should().Be(Enum.GetValues<LookPose>().Length, "every pose is used and is in the sheet once");
        (animation.Width, animation.Height).Should().Be((3 * Edge, 3 * Edge), "a small sheet is read quickly on a phone");
        using var still = SKBitmap.Decode(animation.Still);
        still.Width.Should().Be(Edge);
        still.GetPixel(0, 0).Alpha.Should().Be(0);
    }

    [Fact]
    public void Every_motion_is_many_small_steps_the_player_can_carry_the_head_through()
    {
        foreach (var state in BotLookStates.All)
        {
            var moves = LookAnimator.Moves(state);

            moves.Count.Should().BeLessThanOrEqualTo(
                DeploymentPolicy.HostedMaxLookFramesPerState,
                "{0} must play whole on the hosted service",
                state);
            moves.Should().OnlyContain(move => move.Milliseconds >= SpriteSheetRules.MinimumFrameMilliseconds);
            moves.Should().OnlyContain(
                move => Math.Abs(move.Turn) <= 5 && Math.Abs(move.X) <= 0.05f && Math.Abs(move.Y) <= 0.05f,
                "{0} is a person moving their head, not a picture thrown about",
                state);
        }

        LookAnimator.Moves(BotLookStates.Thinking).Select(move => move.Pose).Should()
            .Contain([LookPose.Think, LookPose.Tap], "thinking taps a finger on the chin");
        LookAnimator.Moves(BotLookStates.Talking).Select(move => move.Milliseconds).Distinct().Count()
            .Should().BeGreaterThan(4, "speech has an uneven beat");
    }

    [Fact]
    public void A_state_never_holds_more_frames_than_the_server_allows()
    {
        using var poses = PoseSheet.Read(Sheet(), Edge, sheetKey).Poses!;

        var animation = LookAnimator.Compose(poses, 2, 8 * 1024 * 1024)!;

        animation.Description.States.Values.Should().OnlyContain(frames => frames.Count <= 2);
    }

    [Theory]
    [InlineData(true)]
    [InlineData(false)]
    public void A_look_made_from_one_picture_moves_in_every_state(bool flatBackground)
    {
        using var picture = Canvas(Edge, Edge, canvas =>
        {
            if (flatBackground)
            {
                canvas.Clear(SKColors.White);
            }
            else
            {
                Fill(canvas, new SKRect(0, 0, Edge / 2, Edge), SKColors.DarkGreen);
                Fill(canvas, new SKRect(Edge / 2, 0, Edge, Edge), SKColors.SaddleBrown);
            }

            Draw(canvas, new SKRect(0, 0, Edge, Edge), new Figure(skin, jacket), 0, 0, 0);
        });

        using var poses = PoseSheet.FromPicture(Png(picture), Edge)!;
        var animation = LookAnimator.Compose(poses, 12, 8 * 1024 * 1024)!;

        poses.CutOut.Should().Be(flatBackground);
        SpriteSheetRules.Validate(animation.Description, animation.Width, animation.Height, 12, Edge).Refusal.Should().BeNull();
        (animation.Width, animation.Height).Should().Be((Edge, Edge), "one picture is one pose");
        foreach (var state in BotLookStates.All.Where(state => state != BotLookStates.Rest))
        {
            Places(animation.Description.States[state]).Should().BeGreaterThan(1, "{0} must move even with one picture", state);
        }

        if (!flatBackground)
        {
            using var sheet = SKBitmap.Decode(animation.Sheet);
            sheet.GetPixel(0, 0).Alpha.Should().Be(255, "a picture that kept its background always fills its frame");
            sheet.GetPixel(Edge - 1, Edge - 1).Alpha.Should().Be(255);

            // Set from the middle of its bottom edge, the picture must still cover its whole frame in every key.
            foreach (var key in animation.Description.States.Values.SelectMany(keys => keys))
            {
                key.Turn.Should().Be(0, "a picture with a background cannot turn inside its square");
                (key.Y, key.Zoom - 1 - key.Y).Should().Match<(float Below, float Above)>(
                    slack => slack.Below >= 0 && slack.Above >= -0.0001f,
                    "the picture reaches the top and the bottom of the frame");
                ((key.Zoom - 1) / 2).Should().BeGreaterThanOrEqualTo(Math.Abs(key.X) - 0.0001f, "and both sides");
            }
        }
    }

    [Fact]
    public void A_pose_drawn_a_little_off_is_set_over_the_neutral_pose()
    {
        // The thinking pose has a hand raised at one side, which pulls where its footing is found.
        var read = PoseSheet.Read(Sheet(decorate: canvas =>
        {
            var area = SKRect.Create(0, 341.33f, 341.33f, 341.33f);
            Fill(canvas, new SKRect(area.MidX + 9 + 95, area.Top + 150, area.MidX + 9 + 140, area.Bottom), jacket);
        }), Edge, sheetKey);

        using var poses = read.Poses!;

        var neutral = poses.For(LookPose.Neutral);
        var thinking = poses.For(LookPose.Think);
        HeadMiddle(thinking).Should().BeApproximately(
            HeadMiddle(neutral),
            2,
            "the face lies over the neutral face, so one pose fades into the other without a double edge");
    }

    #endregion

    #region Prompts

    [Fact]
    public void The_pose_sheet_is_asked_for_as_one_picture_on_the_key_colour()
    {
        var key = KeyColour.For("A teddy bear.");

        var fromPicture = LookPrompts.PoseSheet(string.Empty, true, key);
        var fromWords = LookPrompts.PoseSheet("A teddy bear", false, key);

        fromPicture.Should().Contain("attached picture").And.Contain("3 by 3 grid").And.Contain(key.Hex);
        fromWords.Should().Contain("finger resting on the chin").And.Contain("finger lifted a little off the chin");
        fromWords.Should().Contain("one character: A teddy bear.").And.Contain("headshot").And.Contain("show all of it");
        LookPrompts.Picture("A secretary", key).Should().Contain("A secretary.").And.Contain("headshot").And.Contain("flat");
    }

    #endregion

    #region Drawing

    private sealed record Figure(SKColor Face, SKColor Clothes);

    private static byte[] Sheet(
        Func<int, Figure?>? figures = null,
        Action<SKCanvas>? background = null,
        Action<SKCanvas>? decorate = null)
    {
        // Each figure sits off its cell's centre, as a model draws them, by a different amount in each cell.
        int[] offsets = [0, 14, -12, 9, -16, 6, -8, 15, -5];
        using var sheet = Canvas(1024, 1024, canvas =>
        {
            canvas.Clear(new SKColor(250, 6, 247));
            background?.Invoke(canvas);
            for (var cell = 0; cell < 9; cell++)
            {
                var figure = figures is null ? new Figure(skin, jacket) : figures(cell);
                if (figure is not null)
                {
                    var area = SKRect.Create(cell % 3 * 341.33f, cell / 3 * 341.33f, 341.33f, 341.33f);
                    Draw(canvas, area, figure, offsets[cell], Math.Abs(offsets[cell]) / 2, cell);
                }
            }

            decorate?.Invoke(canvas);
        });
        if (background is null)
        {
            Speckle(sheet, 10);
        }

        return Png(sheet);
    }

    // A head on shoulders that run off the bottom of the area, with a mouth that differs by pose.
    private static void Draw(SKCanvas canvas, SKRect area, Figure figure, float shiftX, float shiftY, int pose)
    {
        var unit = area.Width / 10;
        var middle = area.MidX + shiftX;
        canvas.Save();
        canvas.ClipRect(area);
        Fill(canvas, new SKRect(middle - (3 * unit), area.Top + (6 * unit) + shiftY, middle + (3 * unit), area.Bottom), figure.Clothes);
        using var face = new SKPaint { Color = figure.Face, IsAntialias = true };
        canvas.DrawCircle(middle, area.Top + (4 * unit) + shiftY, 2.2f * unit, face);
        Fill(
            canvas,
            new SKRect(middle - unit, area.Top + (4.8f * unit) + shiftY, middle + unit, area.Top + ((5 + (pose * 0.05f)) * unit) + shiftY),
            SKColors.DarkRed);
        canvas.Restore();
    }

    private static SKBitmap Canvas(int width, int height, Action<SKCanvas> draw)
    {
        var bitmap = new SKBitmap(new SKImageInfo(width, height, SKColorType.Bgra8888, SKAlphaType.Premul));
        using var canvas = new SKCanvas(bitmap);
        draw(canvas);
        canvas.Flush();
        return bitmap;
    }

    private static SKBitmap Backdrop(
        int width,
        int height,
        Func<int, int, SKColor> colour,
        Action<SKCanvas>? draw = null)
    {
        var bitmap = new SKBitmap(new SKImageInfo(width, height, SKColorType.Bgra8888, SKAlphaType.Premul));
        var pixels = new SKColor[width * height];
        for (var y = 0; y < height; y++)
        {
            for (var x = 0; x < width; x++)
            {
                pixels[(y * width) + x] = colour(x, y);
            }
        }

        bitmap.Pixels = pixels;
        if (draw is not null)
        {
            using var canvas = new SKCanvas(bitmap);
            draw(canvas);
            canvas.Flush();
        }

        return bitmap;
    }

    private static void Fill(SKCanvas canvas, SKRect area, SKColor colour)
    {
        using var paint = new SKPaint { Color = colour };
        canvas.DrawRect(area, paint);
    }

    // The fill a model draws is never exactly one colour. The seed keeps the test the same on every run.
    private static void Speckle(SKBitmap bitmap, int amount)
    {
        var random = new Random(7);
        var pixels = bitmap.Pixels;
        for (var index = 0; index < pixels.Length; index++)
        {
            byte Shift(byte value) => (byte)Math.Clamp(value + random.Next(-amount, amount + 1), 0, 255);

            var colour = pixels[index];
            if (BackgroundKey.Distance(colour, magenta) < 30)
            {
                pixels[index] = new SKColor(Shift(colour.Red), Shift(colour.Green), Shift(colour.Blue));
            }
        }

        bitmap.Pixels = pixels;
    }

    // How many different places and poses a state's keys hold: more than one means it moves.
    private static int Places(IReadOnlyList<SpriteFrame> keys) =>
        keys.Select(key => (key.Frame, key.X, key.Y, key.Turn, key.Zoom)).Distinct().Count();

    // The middle of the face, across: the mean column of its skin.
    private static double HeadMiddle(SKBitmap frame)
    {
        double sum = 0;
        var count = 0;
        for (var y = 0; y < frame.Height; y++)
        {
            for (var x = 0; x < frame.Width; x++)
            {
                var colour = frame.GetPixel(x, y);
                if (colour.Alpha >= 128 && Math.Abs(colour.Red - skin.Red) < 24 && Math.Abs(colour.Blue - skin.Blue) < 24)
                {
                    sum += x;
                    count++;
                }
            }
        }

        return sum / count;
    }

    private static double Footing(SKBitmap frame)
    {
        double sum = 0;
        var count = 0;
        for (var y = frame.Height - 20; y < frame.Height; y++)
        {
            for (var x = 0; x < frame.Width; x++)
            {
                if (frame.GetPixel(x, y).Alpha >= 128)
                {
                    sum += x;
                    count++;
                }
            }
        }

        return sum / count;
    }

    private static byte[] Png(SKBitmap bitmap)
    {
        using var image = SKImage.FromBitmap(bitmap);
        using var encoded = image.Encode(SKEncodedImageFormat.Png, 100);
        return encoded.ToArray();
    }

    #endregion
}
