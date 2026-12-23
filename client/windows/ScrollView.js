import React from 'react'
import Base from 'react-native-windows/Libraries/Components/ScrollView/ScrollView'

// A scroll view takes a press away from the button under it when it scrolls during the press, also from
// a button in a dialog that the scroll view opened. Then a click does nothing, for example while a reply
// arrives. A mouse never scrolls by dragging, and Windows itself ends a touch that starts to scroll.
export default function ScrollView(props) {
    return <Base disableScrollViewPanResponder {...props} />
}
ScrollView.displayName = 'ScrollView'
ScrollView.Context = Base.Context
