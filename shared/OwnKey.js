.pragma library
// Own-property check immune to prototype keys (__proto__, constructor, toString) and nullish inputs.
function has(obj, key) {
    return obj !== null && obj !== undefined && Object.prototype.hasOwnProperty.call(obj, key);
}
