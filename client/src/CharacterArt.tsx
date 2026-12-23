import React from 'react'
import { View, type ViewStyle } from 'react-native'
import { characterName, type Character } from './character'
import type { Pose } from './poses'
import { enamel, shell, useTheme } from './theme'

// One 100-unit drawing for all hosts. Full portraits add the shoulders behind the head.
// Each part is positioned in the same coordinate system, including at small chat sizes.
export default React.memo(function CharacterArt({
    look, size, full = false, pose = 'Rest', decorative = false, visorOnly = false,
}: {
    look: Character
    size: number
    full?: boolean
    pose?: Pose
    decorative?: boolean
    visorOnly?: boolean
}) {
    const c = useTheme()
    const { family, color, expression, tilt } = look
    const { mid, light, deep } = shell[color]
    const flat = c.quiet && !full
    const { visor, bevel, shine, leaf, vein } = enamel
    const u = size / 100
    const angle = tilt === 'left' ? '-8deg' : tilt === 'right' ? '8deg' : '0deg'
    function part(x: number, y: number, w: number, h: number, fill: string,
                  radius = Math.min(w, h) / 2, rotate = 0, extra?: ViewStyle) {
        return <View style={{
            position: 'absolute', left: x * u, top: y * u, width: w * u, height: h * u,
            backgroundColor: fill, borderRadius: radius * u,
            ...(rotate && { transform: [{ rotate: rotate + 'deg' }] }), ...extra,
        }} />
    }
    const pair = (draw: (left: boolean) => React.ReactNode) => (
        <>{draw(true)}{draw(false)}</>
    )
    function crown() {
        switch (family) {
            case 'beacon':
                return <>
                    {part(50, 9, 5, 20, deep, 2, 26)}
                    {part(48, 1, 17, 17, deep)}
                    {part(48, 1, 16, 13, mid)}
                    {part(51, 3, 6, 4, shine, 2, -22)}
                </>
            case 'fox':
                return pair(left => <>
                    {part(left ? 10 : 64, 5, 26, 34, mid, 4, left ? -15 : 15, {
                        [left ? 'borderTopRightRadius' : 'borderTopLeftRadius']: 24 * u,
                    })}
                    {part(left ? 15 : 70, 11, 15, 22, deep, 2, left ? -25 : 25)}
                </>)
            case 'sprout':
                return pair(left => <>
                    {part(left ? 23 : 49, left ? 5 : 1, 28, left ? 18 : 22, leaf, 2, left ? 12 : -11, left
                        ? { borderTopRightRadius: 18 * u, borderBottomLeftRadius: 18 * u }
                        : { borderTopLeftRadius: 18 * u, borderBottomRightRadius: 18 * u })}
                    {part(left ? 34 : 48, left ? 18 : 16, 18, 3, vein, 2, left ? 34 : -41)}
                </>)
            case 'orbit':
                return pair(left => <>
                    {part(left ? 26 : 69, 9, 5, 22, deep, 2, left ? -35 : 35)}
                    {part(left ? 16 : 70, 2, 14, 14, mid)}
                    {part(left ? 19 : 73, 5, 8, 8, light)}
                </>)
        }
    }
    const ink = pose === 'Failed' ? c.error : pose === 'Rest' ? (flat ? mid : light) : c.live
    function eye(left: boolean) {
        const x = left ? 34 : 66
        const mood = pose === 'Rest' ? expression :
            pose === 'Thinking' || pose === 'Waiting' ? 'curious' : pose === 'Writing' ? 'happy' : 'bright'
        if (pose === 'Failed' || pose === 'Tool' || (mood === 'wink' && !left))
            return part(x - 7, 51, 14, 5, ink, 2.5, pose === 'Failed' ? left ? -18 : 18 : 0)
        if (mood === 'happy') return <>
            {part(x - 9, 49, 12, 5, ink, 2.5, -48)}
            {part(x - 3, 49, 12, 5, ink, 2.5, 48)}
        </>
        const tall = mood === 'curious' && !left
        return part(x - 3.5, tall ? 41 : 46, 7, tall ? 19 : 13, ink)
    }
    const round = family === 'orbit' || family === 'sprout'
    const radius = round ? 32 : family === 'fox' ? 24 : 19
    const display = (
        <>
            {!flat && part(16, 31, 68, 40, bevel, radius - 7)}
            {part(16, 34, 68, 37, visor, radius - 7)}
            {!flat && part(27, 35, 23, 3, bevel)}
            {pair(eye)}
            {flat && pose === 'Rest' ? null : pose === 'Talking' ? part(45, 55, 10, 12, ink) : pose === 'Failed' || pose === 'Listening'
                ? part(45, 60, 10, 3, ink)
                : <>
                    {part(43, 59, 9, 3, ink, 1.5, 40)}
                    {part(48, 59, 9, 3, ink, 1.5, -40)}
                </>}
        </>
    )
    if (visorOnly) return (
        <View style={{ width: size * 0.68, height: size * 0.44 }}>
            <View style={{ position: 'absolute', width: size, height: size, left: -16 * u, top: -29 * u }}>{display}</View>
        </View>
    )
    return (
        <View
            accessible={!decorative}
            accessibilityRole={decorative ? undefined : 'image'}
            accessibilityLabel={decorative ? undefined : [characterName(look), expression, 'tilt ' + tilt].join(', ')}
            style={{ width: size, height: full ? size * 1.22 : size * 0.86 }}
        >
            {full && <>
                {part(16, 69, 68, 50, deep, 24)}
                {part(16, 69, 68, 43, mid, 21)}
                {part(28, 72, 44, 16, deep)}
                {family === 'fox' ? pair(left => <>
                    {part(left ? 22 : 49, 85, 29, 29, bevel)}
                    {part(left ? 25 : 52, 88, 23, 23, visor)}
                    {part(left ? 29 : 56, 91, 9, 9, light)}
                </>) : family === 'sprout' ? pair(left => <>
                    {part(left ? 19 : 50, 87, 31, 28, shine, 3, left ? 12 : -12)}
                    {part(left ? 25 : 55, 95, 20, 3, deep, 1, left ? 12 : -12)}
                </>) : <>
                    {part(38, 88, 24, 24, visor)}
                    {family === 'orbit' ? <>
                        {part(33, 98, 34, 4, light, 2, -24)}
                        {part(44, 94, 12, 12, mid)}
                    </> : part(46, 92, 8, 16, light, 2, 34)}
                </>}
                {pair(left => <>
                    {part(left ? 6 : 76, 88, 18, 27, deep)}
                    {part(left ? 6 : 76, 86, 18, 24, light)}
                    {part(left ? 6 : 76, 91, 18, 21, mid)}
                </>)}
            </>}
            <View style={{ width: size, height: size * 0.86, transform: [{ rotate: angle }] }}>
                {crown()}
                {flat ? <>
                    {part(0, 40, 100, 26, mid)}
                    {part(7, 19, 86, 66, mid, radius)}
                </> : <>
                    {pair(left => <>
                        {part(left ? 1 : 83, 40, 16, 28, deep)}
                        {part(left ? 1 : 83, 39, 16, 23, mid)}
                        {part(left ? 3 : 89, 41, 8, 8, light)}
                    </>)}
                    {part(8, 20, 84, 62, deep, radius)}
                    {part(8, 18, 84, 59, mid, radius)}
                    {part(10, 18, 80, 50, light, radius)}
                    {part(10, 22, 80, 52, mid, radius)}
                    {part(29, 22, 29, 3, shine)}
                    {part(14, 29, 72, 44, light, radius - 5)}
                </>}
                {display}
            </View>
        </View>
    )
})
