package it.ateam.fcmarket

import android.animation.AnimatorInflater
import android.widget.TextView

/** Stile unico dei pulsanti: blu, grigio solo se disattivato, effetto pressione al tocco. */
fun TextView.styleAsButton() {
    setBackgroundResource(R.drawable.bg_button)
    setTextColor(context.getColorStateList(R.color.button_text))
    stateListAnimator = AnimatorInflater.loadStateListAnimator(context, R.animator.button_press)
}

/** Bottone "Add List" (ex Avvia): occhiali tondi sopra la scritta, del colore del testo. */
fun TextView.addListIcon() {
    setCompoundDrawablesWithIntrinsicBounds(0, R.drawable.ic_glasses, 0, 0)
    compoundDrawableTintList = textColors
    compoundDrawablePadding = (2 * resources.displayMetrics.density).toInt()
}
