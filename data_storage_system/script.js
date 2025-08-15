document.addEventListener('DOMContentLoaded', function() {
    const emailInput = document.getElementById('email');
    const emailError = document.getElementById('emailError');

    emailInput.addEventListener('input', function() {
        if (emailInput.validity.valid || emailInput.value === "") {
            emailError.textContent = "";
        } else {
            emailError.textContent = "Please enter a valid email address.";
        }
    });
});
